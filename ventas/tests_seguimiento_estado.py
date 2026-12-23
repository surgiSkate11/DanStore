"""P2 T4 (S5): estado del pedido por token (JSON, público) y refresco automático cada 20 s en el seguimiento."""
from decimal import Decimal
from unittest import mock

from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse

from clientes.cuentas import crear_cuenta
from empresas.models import SuscripcionEmpresa
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto

from .models import Venta
from .tests_pedido_publico import AHORA, MISMO_DIA

CLAVE = 'Clave-segura-123'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.addCleanup(caches['ratelimit'].clear)
        reloj = mock.patch('django.utils.timezone.now', return_value=AHORA)
        reloj.start()
        self.addCleanup(reloj.stop)
        limite = mock.patch('django_ratelimit.core.time')
        limite.start().time.return_value = 1_700_000_000.0
        self.addCleanup(limite.stop)
        self.tienda, _ = crear_empresa_con_dueno('seguimiento')
        self.otra, _ = crear_empresa_con_dueno('seguimiento-otra')
        tipo = TipoProducto.objects.create(empresa=self.tienda, nombre='General')
        self.pan = Producto.objects.create(empresa=self.tienda, nombre='Pan', tipo_producto=tipo,
                                           precio=Decimal('5.00'), stock=10, estado='disponible')
        crear_cuenta(self.tienda, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        self.client.post(reverse('tienda_ingresar', args=[self.tienda.slug]),
                         {'usuario': 'ana@example.com', 'password': CLAVE})
        respuesta = self.client.post(reverse('pedido_crear', args=[self.tienda.slug]), {
            f'cantidad_{self.pan.pk}': '2', 'nombre': 'Ana Pérez', 'telefono': '0991234567', 'cedula': '',
            'tipo_entrega': 'retiro', 'direccion_entrega': 'Calle Secreta 99', 'fecha_hora_entrega': MISMO_DIA,
            'metodo_pago': 'transferencia'})
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        self.pedido = Venta.objects.get()
        self.client.logout()  # el seguimiento es público: se consulta sin sesión

    def url_estado(self, token=None, slug=None):
        return reverse('pedido_estado', args=[slug or self.tienda.slug, token or self.pedido.token])

    def cambiar(self, **campos):
        Venta.objects.filter(pk=self.pedido.pk).update(**campos)


class EstadoPorTokenTests(Base):
    def test_responde_el_estado_sin_iniciar_sesion(self):
        respuesta = self.client.get(self.url_estado())
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertEqual((datos['ok'], datos['estado'], datos['estado_texto'], datos['final']),
                         (True, 'pendiente_pago', 'Recibido', False))

    def test_trae_solo_el_estado_y_las_fechas_no_datos_personales(self):
        datos = self.client.get(self.url_estado()).json()
        self.assertEqual(set(datos), {'ok', 'estado', 'estado_texto', 'final', 'creado_en', 'actualizado_en'})
        self.assertEqual(datos['creado_en'], self.pedido.creado_en.isoformat())
        self.assertEqual(datos['actualizado_en'], self.pedido.actualizado_en.isoformat())
        contenido = self.client.get(self.url_estado()).content.decode()
        for privado in ('Ana', '0991234567', 'Calle Secreta', 'ana@example.com', self.pedido.numero_factura, 'Pan'):
            self.assertNotIn(privado, contenido)

    def test_refleja_cada_cambio_de_estado_con_el_texto_que_ve_el_cliente(self):
        for estado, texto, final in (
            ('pagado', 'Confirmado', False), ('en_preparacion', 'Preparando', False),
            ('listo', 'Listo para retirar', False), ('en_camino', 'En camino', False),
            ('completada', 'Entregado', True), ('anulada', 'Cancelado', True),
        ):
            with self.subTest(estado=estado):
                self.cambiar(estado=estado)
                datos = self.client.get(self.url_estado()).json()
                self.assertEqual((datos['estado'], datos['estado_texto'], datos['final']), (estado, texto, final))

    def test_listo_a_domicilio_dice_listo_para_enviar(self):
        self.cambiar(estado='listo', tipo_entrega='domicilio')
        self.assertEqual(self.client.get(self.url_estado()).json()['estado_texto'], 'Listo para enviar')

    def test_la_respuesta_no_se_guarda_en_cache(self):
        cabecera = self.client.get(self.url_estado())['Cache-Control']
        self.assertIn('no-cache', cabecera)
        self.assertIn('no-store', cabecera)

    def test_no_cambia_nada_en_el_pedido(self):
        antes = Venta.objects.values().get(pk=self.pedido.pk)
        self.client.get(self.url_estado())
        self.assertEqual(Venta.objects.values().get(pk=self.pedido.pk), antes)

    def test_un_token_que_no_existe_da_404(self):
        respuesta = self.client.get(self.url_estado(token='3f2b8e1c-0000-4000-8000-000000000000'))
        self.assertEqual(respuesta.status_code, 404)

    def test_el_token_de_otra_tienda_da_404(self):
        self.assertEqual(self.client.get(self.url_estado(slug=self.otra.slug)).status_code, 404)

    def test_una_venta_de_mostrador_da_404(self):
        self.cambiar(canal='mostrador')
        self.assertEqual(self.client.get(self.url_estado()).status_code, 404)

    def test_solo_acepta_get(self):
        self.assertEqual(self.client.post(self.url_estado()).status_code, 405)

    def test_sigue_respondiendo_si_la_tienda_se_suspende_como_la_pagina_del_pedido(self):
        SuscripcionEmpresa.objects.filter(empresa=self.tienda).delete()
        self.assertEqual(self.client.get(self.url_estado()).status_code, 200)
        self.assertEqual(self.client.get(reverse('pedido_publico', args=[self.tienda.slug, self.pedido.token])).status_code,
                         200)


class PaginaDeSeguimientoTests(Base):
    def pagina(self):
        return self.client.get(reverse('pedido_publico', args=[self.tienda.slug, self.pedido.token]))

    def test_la_pagina_apunta_al_endpoint_y_refresca_cada_20_segundos(self):
        respuesta = self.pagina()
        self.assertContains(respuesta, f'data-url-estado="{self.url_estado()}"')
        self.assertContains(respuesta, 'data-intervalo-ms="20000"')
        self.assertContains(respuesta, 'data-estado-pedido')

    def test_la_pagina_sigue_mostrando_el_pedido_como_antes(self):
        respuesta = self.pagina()
        self.assertContains(respuesta, f'Pedido {self.pedido.numero_factura}')
        self.assertContains(respuesta, 'Recibido')
        self.assertContains(respuesta, 'Transfiere $')
        self.assertContains(respuesta, 'Volver a la tienda')

    def test_el_script_detiene_el_refresco_en_estados_finales_y_no_usa_servicios_externos(self):
        contenido = self.pagina().content.decode()
        self.assertIn('datos.final', contenido)
        self.assertIn('clearInterval', contenido)
        self.assertNotIn('http://', contenido.split('<script>')[1])
        self.assertNotIn('https://', contenido.split('<script>')[1])
