"""Tienda T2 (S3): cada tienda tiene su propio ingreso de clientes, aislado del personal y de otras tiendas."""
from django.contrib.auth.hashers import check_password
from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno, plan_con_modulos

from .cuentas import crear_cuenta, cuenta_de_la_sesion
from .models import CuentaCliente

CLAVE = 'Clave-segura-123'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.tienda_a, self.dueno_a = crear_empresa_con_dueno('tienda-a')
        self.tienda_b, _ = crear_empresa_con_dueno('tienda-b')

    def url(self, nombre, empresa=None):
        return reverse(nombre, args=[(empresa or self.tienda_a).slug])

    def registrar(self, empresa=None):
        """Tienda T9: ya no hay registro libre; la cuenta la crea el sistema (el cajero) y el cliente ingresa."""
        crear_cuenta(empresa or self.tienda_a, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE,
                     cedula='0102030405')
        return self.ingresar(empresa)

    def ingresar(self, empresa=None, email='ana@example.com', password=CLAVE):
        return self.client.post(self.url('tienda_ingresar', empresa), {'usuario': email, 'password': password})


class SinRegistroLibreTests(Base):
    """Tienda T9 (S14): la cuenta de caja la crea el personal (el registro propio de la Tienda T3 vive en /registro/)."""

    def test_la_ruta_de_registro_no_existe(self):
        for metodo in ('get', 'post'):
            with self.subTest(metodo=metodo):
                respuesta = getattr(self.client, metodo)('/tienda/tienda-a/registrarse/', {
                    'nombre': 'Intruso', 'telefono': '0990000000', 'cedula': '0102030405',
                    'email': 'x@example.com', 'password': CLAVE})
                self.assertEqual(respuesta.status_code, 404)
        self.assertFalse(CuentaCliente.objects.exists())

    def test_el_ingreso_es_un_formulario_limpio_sin_recuperacion_aparte(self):
        respuesta = self.client.get(self.url('tienda_ingresar'))
        self.assertNotContains(respuesta, 'Crea tu cuenta')
        self.assertNotContains(respuesta, 'registrarse')
        self.assertNotContains(respuesta, 'olvidaste tu contraseña')  # T10: login limpio

    def test_la_clave_se_guarda_cifrada_y_el_correo_sin_mayusculas(self):
        cuenta = crear_cuenta(self.tienda_a, 'Ana', '099', 'ANA@Example.com', CLAVE, cedula='0102030405')
        self.assertEqual(cuenta.email, 'ana@example.com')
        self.assertNotEqual(cuenta.password, CLAVE)
        self.assertTrue(check_password(CLAVE, cuenta.password))
        self.assertEqual(self.ingresar(email='Ana@EXAMPLE.com').status_code, 302)


class IngresoTests(Base):
    def setUp(self):
        super().setUp()
        self.registrar()
        self.client.logout()

    def test_ingresar_con_la_clave_correcta_abre_la_sesion_solo_en_esa_tienda(self):
        respuesta = self.ingresar()
        self.assertEqual(respuesta.status_code, 302)
        cuenta = CuentaCliente.objects.get()
        self.assertEqual(self.client.session[f'tienda_cliente_{self.tienda_a.pk}'], cuenta.pk)
        self.assertNotIn(f'tienda_cliente_{self.tienda_b.pk}', self.client.session)

    def test_clave_o_correo_incorrecto_da_un_mensaje_generico(self):
        for email, clave in (('ana@example.com', 'otra-clave-9'), ('nadie@example.com', CLAVE)):
            with self.subTest(email=email):
                respuesta = self.ingresar(email=email, password=clave)
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, 'Usuario o contraseña incorrectos.')
                self.assertNotIn(f'tienda_cliente_{self.tienda_a.pk}', self.client.session)

    def test_la_cuenta_de_una_tienda_no_sirve_en_otra(self):
        respuesta = self.ingresar(empresa=self.tienda_b)
        self.assertContains(respuesta, 'Usuario o contraseña incorrectos.')

    def test_salir_cierra_solo_la_sesion_de_la_tienda(self):
        self.ingresar()
        self.client.post(self.url('tienda_salir'))
        self.assertNotIn(f'tienda_cliente_{self.tienda_a.pk}', self.client.session)

    def test_salir_por_get_no_cierra_la_sesion(self):
        self.ingresar()
        self.assertEqual(self.client.get(self.url('tienda_salir')).status_code, 405)
        self.assertIn(f'tienda_cliente_{self.tienda_a.pk}', self.client.session)

    def test_una_cuenta_desactivada_no_ingresa(self):
        CuentaCliente.objects.update(activa=False)
        self.assertContains(self.ingresar(), 'Usuario o contraseña incorrectos.')


class AislamientoTests(Base):
    def test_un_cliente_de_la_tienda_no_entra_al_panel(self):
        self.registrar()
        for nombre in ('dashboard_tenant', 'lista_productos', 'lista_ventas'):
            with self.subTest(vista=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn(reverse('login'), respuesta['Location'])

    def test_la_sesion_guardada_de_otra_tienda_no_se_acepta(self):
        self.registrar(empresa=self.tienda_b)
        cuenta_b = CuentaCliente.objects.get(empresa=self.tienda_b)
        sesion = self.client.session
        sesion[f'tienda_cliente_{self.tienda_a.pk}'] = cuenta_b.pk  # alguien copia el id a mano
        sesion.save()
        respuesta = self.client.get(self.url('tienda_publica'))
        self.assertIsNone(cuenta_de_la_sesion(respuesta.wsgi_request, self.tienda_a))

    def test_sin_el_modulo_tienda_no_hay_ingreso_ni_primer_acceso(self):
        cerrada, _ = crear_empresa_con_dueno('cerrada', plan=plan_con_modulos('ventas'))
        self.assertEqual(self.client.get(self.url('tienda_ingresar', cerrada)).status_code, 404)
        self.assertEqual(self.client.get(self.url('tienda_activar', cerrada)).status_code, 404)


class CabeceraDeLaTiendaTests(Base):
    def test_sin_sesion_la_tienda_ofrece_ingresar_y_con_sesion_muestra_el_nombre_y_salir(self):
        respuesta = self.client.get(self.url('tienda_publica'))
        self.assertContains(respuesta, self.url('tienda_ingresar'))
        self.registrar()
        respuesta = self.client.get(self.url('tienda_publica'))
        self.assertContains(respuesta, 'Ana Pérez')
        self.assertContains(respuesta, self.url('tienda_salir'))
        otra = self.client.get(self.url('tienda_publica', self.tienda_b))
        self.assertNotContains(otra, 'Ana Pérez')
