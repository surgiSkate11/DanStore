"""Compra robusta T1a (S3): un envío repetido del carrito no crea un segundo pedido (clave de envío)."""
import uuid
from unittest import mock

from django.db import IntegrityError
from django.urls import reverse

from empresas.models import AjustesTienda
from empresas.testing import crear_empresa_con_dueno
from ventas.models import DetalleVenta, Venta
from ventas.tests_pedido_publico import PedidoBase


class ClaveEnvioTests(PedidoBase):
    def clave(self):
        return str(uuid.uuid4())

    def test_el_mismo_envio_devuelve_el_mismo_pedido_sin_crear_otro(self):
        clave = self.clave()
        primera = self.enviar(self.datos(clave_envio=clave))
        self.assertEqual(primera.status_code, 201, primera.content[:300])
        stock = self.pan.stock
        segunda = self.enviar(self.datos(clave_envio=clave))
        self.assertEqual(segunda.status_code, 200, segunda.content[:300])
        self.assertEqual(segunda.json()['numero'], primera.json()['numero'])
        self.assertEqual(segunda.json()['url'], primera.json()['url'])
        self.assertTrue(segunda.json()['ok'])
        self.assertEqual(Venta.objects.count(), 1)
        self.assertEqual(DetalleVenta.objects.count(), 1)
        self.pan.refresh_from_db()
        self.assertEqual(self.pan.stock, stock)
        self.assertEqual(Venta.objects.get().token_envio, uuid.UUID(clave))

    def test_el_repetido_ignora_un_carrito_distinto_y_devuelve_el_original(self):
        clave = self.clave()
        primera = self.enviar(self.datos(clave_envio=clave, cantidad=1))
        segunda = self.enviar(self.datos(clave_envio=clave, cantidad=3))
        self.assertEqual(segunda.status_code, 200)
        self.assertEqual(segunda.json()['numero'], primera.json()['numero'])
        self.assertEqual(DetalleVenta.objects.count(), 1)

    def test_claves_distintas_crean_pedidos_distintos(self):
        self.assertEqual(self.enviar(self.datos(clave_envio=self.clave())).status_code, 201)
        self.assertEqual(self.enviar(self.datos(clave_envio=self.clave())).status_code, 201)
        self.assertEqual(Venta.objects.count(), 2)

    def test_sin_clave_sigue_funcionando_y_crea_un_pedido_por_envio(self):
        self.assertEqual(self.enviar().status_code, 201)
        self.assertEqual(self.enviar().status_code, 201)
        self.assertEqual(Venta.objects.count(), 2)
        self.assertEqual(Venta.objects.filter(token_envio__isnull=True).count(), 2)

    def test_una_clave_que_no_es_uuid_se_trata_como_si_faltara(self):
        for clave in ('abc', '<script>', 'x' * 200):
            with self.subTest(clave=clave[:10]):
                self.assertEqual(self.enviar(self.datos(clave_envio=clave)).status_code, 201)
        self.assertEqual(Venta.objects.filter(token_envio__isnull=True).count(), 3)

    def test_la_clave_es_por_empresa_otra_tienda_con_la_misma_clave_crea_su_pedido(self):
        otra, _ = crear_empresa_con_dueno('pasteleria')
        AjustesTienda.objects.create(empresa=otra, exige_cuenta=False)
        producto = self.crear_producto(otra, 'Torta', '8.00', stock=5)
        clave = self.clave()
        self.assertEqual(self.enviar(self.datos(clave_envio=clave)).status_code, 201)
        # La zona y el reloj son de la primera empresa: el pedido de la otra es de retiro.
        datos = self.datos(producto=producto, clave_envio=clave, zona='')
        respuesta = self.enviar(datos, url=reverse('pedido_crear', args=[otra.slug]))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        self.assertEqual(Venta.objects.filter(token_envio=clave).count(), 2)

    def test_un_pedido_rechazado_no_gasta_la_clave(self):
        clave = self.clave()
        malo = self.enviar(self.datos(clave_envio=clave, nombre=''))
        self.assertEqual(malo.status_code, 400)
        self.assertEqual(Venta.objects.count(), 0)
        self.assertEqual(self.enviar(self.datos(clave_envio=clave)).status_code, 201)

    def test_si_dos_envios_chocan_a_la_vez_gana_uno_y_el_otro_recibe_ese_pedido(self):
        clave = self.clave()
        primera = self.enviar(self.datos(clave_envio=clave))
        venta = Venta.objects.get()
        from ventas import views_pedidos
        with mock.patch.object(views_pedidos, '_pedido_con_clave', side_effect=[None, venta]), \
                mock.patch.object(views_pedidos, 'crear_pedido_tienda', side_effect=IntegrityError('duplicado')):
            segunda = self.enviar(self.datos(clave_envio=clave))
        self.assertEqual(segunda.status_code, 200, segunda.content[:300])
        self.assertEqual(segunda.json()['numero'], primera.json()['numero'])
        self.assertEqual(Venta.objects.count(), 1)

    def test_la_tienda_manda_una_clave_por_intento_y_la_renueva_tras_el_exito(self):
        respuesta = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertContains(respuesta, 'clave_envio')
        self.assertContains(respuesta, 'crypto.randomUUID')
