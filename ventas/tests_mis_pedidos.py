"""P2 T3 (S4): «Mis pedidos» del cliente de la tienda y datos para «Volver a pedir» (solo servidor)."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse

from clientes.cuentas import crear_cuenta
from empresas.models import SuscripcionEmpresa, ZonaEnvio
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
        self.tienda, _ = crear_empresa_con_dueno('mis-pedidos')
        self.otra, _ = crear_empresa_con_dueno('mis-pedidos-otra')
        self.pan = self.producto(self.tienda, 'Pan de yuca', '5.00', stock=10)
        self.cafe = self.producto(self.tienda, 'Café molido', '3.50', stock=10)
        self.ana = crear_cuenta(self.tienda, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        self.beto = crear_cuenta(self.tienda, 'Beto Ruiz', '0997654321', 'beto@example.com', CLAVE, cedula='1102030405')

    def producto(self, empresa, nombre, precio, stock=10, estado='disponible'):
        tipo, _ = TipoProducto.objects.get_or_create(empresa=empresa, nombre='General')
        return Producto.objects.create(empresa=empresa, nombre=nombre, tipo_producto=tipo,
                                       precio=Decimal(precio), stock=stock, estado=estado)

    def url(self, nombre, *args, empresa=None):
        return reverse(nombre, args=[(empresa or self.tienda).slug, *args])

    def ingresar(self, correo='ana@example.com', empresa=None):
        self.client.logout()
        respuesta = self.client.post(self.url('tienda_ingresar', empresa=empresa),
                                     {'usuario': correo, 'password': CLAVE})
        self.assertEqual(respuesta.status_code, 302)

    def pedir(self, lineas, correo='ana@example.com', empresa=None):
        """Hace un pedido real por la página (con la sesión del cliente) y devuelve la `Venta`."""
        self.ingresar(correo, empresa)
        datos = {f'cantidad_{producto.pk}': str(cantidad) for producto, cantidad in lineas}
        datos.update({'nombre': 'Ana Pérez', 'telefono': '0991234567', 'cedula': '', 'tipo_entrega': 'retiro',
                      'direccion_entrega': '', 'fecha_hora_entrega': MISMO_DIA, 'metodo_pago': 'transferencia'})
        respuesta = self.client.post(self.url('pedido_crear', empresa=empresa), datos)
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        return Venta.objects.get(numero_factura=respuesta.json()['numero'], empresa=empresa or self.tienda)


class MisPedidosTests(Base):
    def test_sin_sesion_manda_a_ingresar(self):
        respuesta = self.client.get(self.url('tienda_mis_pedidos'))
        self.assertRedirects(respuesta, self.url('tienda_ingresar'), fetch_redirect_response=False)

    def test_solo_aparecen_mis_pedidos_de_esta_tienda(self):
        mio = self.pedir([(self.pan, 1)])
        de_beto = self.pedir([(self.cafe, 1)], correo='beto@example.com')
        crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        pan_otra = self.producto(self.otra, 'Pan de otra', '4.00')
        de_otra_tienda = self.pedir([(pan_otra, 1)], empresa=self.otra)
        self.ingresar()
        respuesta = self.client.get(self.url('tienda_mis_pedidos'))
        self.assertEqual(respuesta.status_code, 200)
        # El número de factura se repite entre tiendas (cada una cuenta desde 1): se distingue por el token.
        self.assertContains(respuesta, str(mio.token))
        self.assertNotContains(respuesta, str(de_beto.token))
        self.assertNotContains(respuesta, str(de_otra_tienda.token))

    def test_no_aparecen_ventas_de_mostrador_ni_pedidos_sin_cuenta(self):
        mio = self.pedir([(self.pan, 1)])
        mostrador = self.pedir([(self.cafe, 1)])
        Venta.objects.filter(pk=mostrador.pk).update(canal='mostrador')
        sin_cuenta = self.pedir([(self.cafe, 2)])
        Venta.objects.filter(pk=sin_cuenta.pk).update(cuenta_cliente=None)
        self.ingresar()
        contenido = self.client.get(self.url('tienda_mis_pedidos')).content.decode()
        self.assertIn(mio.numero_factura, contenido)
        self.assertNotIn(mostrador.numero_factura, contenido)
        self.assertNotIn(sin_cuenta.numero_factura, contenido)

    def test_el_mas_nuevo_va_primero_con_su_estado_y_el_enlace_al_seguimiento(self):
        viejo = self.pedir([(self.pan, 1)])
        nuevo = self.pedir([(self.cafe, 1)])
        Venta.objects.filter(pk=viejo.pk).update(creado_en=AHORA - timedelta(days=2))
        Venta.objects.filter(pk=nuevo.pk).update(creado_en=AHORA - timedelta(days=1), estado='en_camino')
        self.ingresar()
        respuesta = self.client.get(self.url('tienda_mis_pedidos'))
        contenido = respuesta.content.decode()
        self.assertLess(contenido.index(nuevo.numero_factura), contenido.index(viejo.numero_factura))
        self.assertContains(respuesta, 'En camino')
        self.assertContains(respuesta, 'Recibido')
        self.assertContains(respuesta, self.url('pedido_publico', nuevo.token))

    def test_sin_pedidos_lo_dice(self):
        self.ingresar()
        self.assertContains(self.client.get(self.url('tienda_mis_pedidos')), 'Aún no has hecho pedidos en esta tienda.')

    def test_tienda_cerrada_da_404(self):
        self.ingresar()
        SuscripcionEmpresa.objects.filter(empresa=self.tienda).delete()
        self.assertEqual(self.client.get(self.url('tienda_mis_pedidos')).status_code, 404)


class VolverAPedirTests(Base):
    def setUp(self):
        super().setUp()
        self.pedido = self.pedir([(self.pan, 3), (self.cafe, 1)])

    def consultar(self, venta=None, **extra):
        return self.client.get(self.url('tienda_volver_a_pedir', (venta or self.pedido).token), **extra)

    def test_devuelve_lo_disponible_con_precio_y_cantidad_actuales(self):
        Producto.objects.filter(pk=self.pan.pk).update(precio=Decimal('5.50'))
        respuesta = self.consultar()
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertTrue(datos['ok'])
        self.assertEqual(datos['numero'], self.pedido.numero_factura)
        self.assertEqual(datos['no_disponibles'], [])
        self.assertEqual(datos['avisos'], [])
        self.assertEqual(sorted(datos['disponibles'], key=lambda p: p['producto_id']), sorted([
            {'producto_id': self.pan.pk, 'nombre': 'Pan de yuca', 'precio': '5.50', 'cantidad': 3, 'stock': 10},
            {'producto_id': self.cafe.pk, 'nombre': 'Café molido', 'precio': '3.50', 'cantidad': 1, 'stock': 10},
        ], key=lambda p: p['producto_id']))

    def test_la_cantidad_se_limita_al_stock_y_avisa(self):
        Producto.objects.filter(pk=self.pan.pk).update(stock=2)
        datos = self.consultar().json()
        pan = next(p for p in datos['disponibles'] if p['producto_id'] == self.pan.pk)
        self.assertEqual((pan['cantidad'], pan['stock']), (2, 2))
        self.assertEqual(datos['avisos'], ['Solo quedan 2 unidades de «Pan de yuca»; pediste 3.'])

    def test_con_una_sola_unidad_el_aviso_va_en_singular(self):
        Producto.objects.filter(pk=self.pan.pk).update(stock=1)
        self.assertEqual(self.consultar().json()['avisos'], ['Solo queda 1 unidad de «Pan de yuca»; pediste 3.'])

    def test_lo_agotado_no_disponible_o_sin_precio_va_aparte_con_su_motivo(self):
        Producto.objects.filter(pk=self.pan.pk).update(stock=0, estado='vendido')
        Producto.objects.filter(pk=self.cafe.pk).update(precio=Decimal('0'))
        datos = self.consultar().json()
        self.assertEqual(datos['disponibles'], [])
        self.assertEqual(sorted(datos['no_disponibles'], key=lambda p: p['producto_id']), sorted([
            {'producto_id': self.pan.pk, 'nombre': 'Pan de yuca', 'motivo': 'Ya no está disponible.'},
            {'producto_id': self.cafe.pk, 'nombre': 'Café molido', 'motivo': 'Ya no se puede pedir en línea.'},
        ], key=lambda p: p['producto_id']))
        self.assertIn('«Pan de yuca»: Ya no está disponible.', datos['avisos'])

    def test_un_producto_disponible_sin_stock_figura_como_agotado(self):
        Producto.objects.filter(pk=self.cafe.pk).update(stock=0)
        datos = self.consultar().json()
        self.assertEqual(datos['no_disponibles'],
                         [{'producto_id': self.cafe.pk, 'nombre': 'Café molido', 'motivo': 'Está agotado.'}])
        self.assertEqual([p['producto_id'] for p in datos['disponibles']], [self.pan.pk])

    def test_no_cambia_nada_en_la_base(self):
        antes = (list(Producto.objects.values_list('pk', 'stock', 'precio')), Venta.objects.count(),
                 Venta.objects.get(pk=self.pedido.pk).estado)
        self.consultar()
        despues = (list(Producto.objects.values_list('pk', 'stock', 'precio')), Venta.objects.count(),
                   Venta.objects.get(pk=self.pedido.pk).estado)
        self.assertEqual(antes, despues)

    def test_el_pedido_de_otro_cliente_da_404_sin_datos(self):
        self.ingresar('beto@example.com')
        respuesta = self.consultar()
        self.assertEqual(respuesta.status_code, 404)
        self.assertNotIn('Pan de yuca', respuesta.content.decode())

    def test_el_pedido_de_otra_tienda_da_404(self):
        crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        self.ingresar(empresa=self.otra)
        respuesta = self.client.get(self.url('tienda_volver_a_pedir', self.pedido.token, empresa=self.otra))
        self.assertEqual(respuesta.status_code, 404)

    def test_un_pedido_sin_cuenta_o_de_mostrador_da_404(self):
        Venta.objects.filter(pk=self.pedido.pk).update(cuenta_cliente=None)
        self.assertEqual(self.consultar().status_code, 404)
        Venta.objects.filter(pk=self.pedido.pk).update(cuenta_cliente=self.ana, canal='mostrador')
        self.assertEqual(self.consultar().status_code, 404)

    def test_sin_sesion_responde_401_json_con_el_enlace_para_ingresar(self):
        self.client.logout()
        respuesta = self.consultar()
        self.assertEqual(respuesta.status_code, 401)
        self.assertEqual(respuesta.json(), {'ok': False, 'errores': {'__all__': ['Ingresa para volver a pedir.']},
                                            'ingresar_url': self.url('tienda_ingresar')})

    def test_solo_acepta_get(self):
        self.assertEqual(self.client.post(self.url('tienda_volver_a_pedir', self.pedido.token)).status_code, 405)

    def test_la_zona_y_otros_datos_del_pedido_no_se_filtran(self):
        ZonaEnvio.objects.create(empresa=self.tienda, nombre='Centro', costo=Decimal('1'))
        contenido = self.consultar().content.decode()
        for dato in ('0991234567', 'Centro', str(self.pedido.token)):
            self.assertNotIn(dato, contenido)
