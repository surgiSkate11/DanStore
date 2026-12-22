"""Tienda T4a (S4, S5, S6): checkout con cuenta de la tienda, entrega configurada, zona y total con envío."""
from decimal import Decimal
from unittest import mock
from urllib.parse import unquote

from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse

from clientes.cuentas import crear_cuenta
from empresas.models import AjustesTienda, ZonaEnvio
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto

from .models import Venta
from .tests_pedido_publico import AHORA, MISMO_DIA

CLAVE = 'Clave-segura-123'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        reloj = mock.patch('django.utils.timezone.now', return_value=AHORA)
        reloj.start()
        self.addCleanup(reloj.stop)
        self.empresa, self.dueno = crear_empresa_con_dueno('checkout')
        self.empresa.telefono_whatsapp = '+593 99 111 2222'
        self.empresa.save(update_fields=['telefono_whatsapp'])
        self.otra, _ = crear_empresa_con_dueno('checkout-otra')
        tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        self.pan = Producto.objects.create(empresa=self.empresa, nombre='Pan', tipo_producto=tipo,
                                           precio=Decimal('10.00'), stock=10, estado='disponible')
        self.zona = ZonaEnvio.objects.create(empresa=self.empresa, nombre='Centro', costo=Decimal('2.50'))
        self.cuenta = crear_cuenta(self.empresa, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE)
        self.url = reverse('pedido_crear', args=[self.empresa.slug])

    def ingresar(self, empresa=None):
        self.client.post(reverse('tienda_ingresar', args=[(empresa or self.empresa).slug]),
                         {'usuario': 'ana@example.com', 'password': CLAVE})

    def datos(self, **extra):
        datos = {f'cantidad_{self.pan.pk}': '2', 'nombre': 'Ana Pérez', 'telefono': '0991234567', 'cedula': '',
                 'tipo_entrega': 'retiro', 'direccion_entrega': '', 'fecha_hora_entrega': MISMO_DIA,
                 'metodo_pago': 'transferencia'}
        datos.update(extra)
        return datos

    def pedir(self, **extra):
        return self.client.post(self.url, self.datos(**extra))


class CuentaObligatoriaTests(Base):
    def setUp(self):
        super().setUp()
        # Desde la Tienda T3 una tienda nueva deja comprar como invitado; aquí el dueño pide cuenta.
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': True})

    def test_sin_cuenta_y_con_cuenta_obligatoria_no_se_crea_el_pedido_y_se_ofrece_ingresar(self):
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 401)
        datos = respuesta.json()
        self.assertEqual(datos['errores']['__all__'], ['Ingresa o crea tu cuenta para hacer el pedido.'])
        self.assertEqual(datos['ingresar_url'], reverse('tienda_ingresar', args=[self.empresa.slug]))
        self.assertFalse(Venta.objects.exists())

    def test_con_la_cuenta_de_la_tienda_el_pedido_queda_ligado_a_ella(self):
        self.ingresar()
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 201)
        self.assertEqual(Venta.objects.get().cuenta_cliente, self.cuenta)

    def test_la_cuenta_de_otra_tienda_no_sirve(self):
        crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE)
        self.ingresar(self.otra)
        self.assertEqual(self.pedir().status_code, 401)
        self.assertFalse(Venta.objects.exists())

    def test_si_la_tienda_no_exige_cuenta_se_puede_comprar_sin_ella(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': False})
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 201)
        self.assertIsNone(Venta.objects.get().cuenta_cliente)


class EntregaYEnvioTests(Base):
    def setUp(self):
        super().setUp()
        self.ingresar()

    def test_domicilio_con_zona_suma_la_tarifa_al_total(self):
        respuesta = self.pedir(tipo_entrega='domicilio', direccion_entrega='Av. 1 y Calle 2', zona=str(self.zona.pk))
        self.assertEqual(respuesta.status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual((venta.envio, venta.zona_envio), (Decimal('2.50'), self.zona))
        self.assertEqual(venta.total, venta.subtotal + venta.iva + Decimal('2.50'))
        mensaje = unquote(respuesta.json()['whatsapp_url'])
        self.assertIn('wa.me/593991112222', respuesta.json()['whatsapp_url'])
        self.assertIn(venta.numero_factura, mensaje)
        self.assertIn(f'Total: ${venta.total}', mensaje)
        self.assertIn('Envío: $2.50 (Centro)', mensaje)

    def test_retiro_no_cobra_envio_aunque_llegue_una_zona(self):
        self.pedir(zona=str(self.zona.pk))
        venta = Venta.objects.get()
        self.assertEqual((venta.envio, venta.zona_envio), (Decimal('0'), None))

    def test_domicilio_sin_zona_o_con_zona_pausada_o_ajena_se_rechaza(self):
        pausada = ZonaEnvio.objects.create(empresa=self.empresa, nombre='Lejos', costo=Decimal('9'), activa=False)
        ajena = ZonaEnvio.objects.create(empresa=self.otra, nombre='Ajena', costo=Decimal('0'))
        for zona in ('', str(pausada.pk), str(ajena.pk), 'abc'):
            with self.subTest(zona=zona):
                respuesta = self.pedir(tipo_entrega='domicilio', direccion_entrega='Av. 1', zona=zona)
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(respuesta.json()['errores']['zona'], ['Elige tu zona de entrega.'])
        self.assertFalse(Venta.objects.exists())

    def test_una_forma_de_entrega_apagada_se_rechaza(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa,
                                               defaults={'domicilio_activo': False, 'retiro_activo': True})
        respuesta = self.pedir(tipo_entrega='domicilio', direccion_entrega='Av. 1', zona=str(self.zona.pk))
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(respuesta.json()['errores']['tipo_entrega'], ['Esta tienda no hace envíos a domicilio.'])
        AjustesTienda.objects.filter(empresa=self.empresa).update(domicilio_activo=True, retiro_activo=False)
        respuesta = self.pedir()
        self.assertEqual(respuesta.json()['errores']['tipo_entrega'], ['Esta tienda no tiene retiro en el local.'])
        self.assertFalse(Venta.objects.exists())


class TiendaMuestraZonasTests(Base):
    def test_la_tienda_muestra_las_zonas_activas_con_su_tarifa_y_la_opcion_de_entrega(self):
        ZonaEnvio.objects.create(empresa=self.empresa, nombre='Pausada', costo=Decimal('4'), activa=False)
        respuesta = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertContains(respuesta, 'data-zona-costo="2.50"')
        self.assertContains(respuesta, 'Centro')
        self.assertNotContains(respuesta, 'Pausada')


class DefectosDeLaVerificacionTests(Base):
    """Verificación independiente de la rama tienda: entradas raras nunca dan 500 ni ensucian datos compartidos."""

    def setUp(self):
        super().setUp()
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': False})

    def test_una_zona_con_digitos_raros_da_400_y_no_500(self):
        for zona in ('²', '١٢', '9' * 5000):
            with self.subTest(zona=zona[:5]):
                respuesta = self.pedir(tipo_entrega='domicilio', direccion_entrega='Av. 1', zona=zona)
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(respuesta.json()['errores']['zona'], ['Elige tu zona de entrega.'])
        self.assertFalse(Venta.objects.exists())

    def test_escribir_los_nueves_del_consumidor_final_no_crea_esa_ficha_con_su_nombre(self):
        from clientes.models import Cliente
        Cliente.objects.filter(ruc_cedula__in=('9999999999999', '9999999999')).delete()
        self.assertEqual(self.pedir(cedula='9999999999999', nombre='Intruso Pérez').status_code, 201)
        ficha = Cliente.objects.get(ruc_cedula='9999999999999')
        self.assertNotEqual(ficha.nombre, 'Intruso Pérez')
        self.assertEqual(ficha.telefono or '', '')

    def test_mas_de_50_con_una_cedula_de_puros_nueves_se_rechaza(self):
        self.pan.precio = Decimal('30.00')
        self.pan.save(update_fields=['precio'])
        for cedula in ('99999', '999999999999'):
            with self.subTest(cedula=cedula):
                respuesta = self.pedir(cedula=cedula)
                self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Venta.objects.exists())


class CedulaDeLaCuentaTests(Base):
    def test_si_no_escribe_la_cedula_se_usa_la_de_su_cuenta(self):
        from clientes.models import CuentaCliente
        CuentaCliente.objects.filter(pk=self.cuenta.pk).update(cedula='0102030405')
        self.ingresar()
        self.pan.precio = Decimal('30.00')  # más de $50: sin cédula se rechazaría
        self.pan.save(update_fields=['precio'])
        self.assertEqual(self.pedir(cedula='').status_code, 201)
        self.assertEqual(Venta.objects.get().ruc_cliente, '0102030405')
