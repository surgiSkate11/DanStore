"""Tienda T2 (S3): cada tienda tiene su propio ingreso de clientes, aislado del personal y de otras tiendas."""
from django.contrib.auth.hashers import check_password
from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno, plan_con_modulos

from .cuentas import cuenta_de_la_sesion
from .models import CuentaCliente

CLAVE = 'Clave-segura-123'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.tienda_a, self.dueno_a = crear_empresa_con_dueno('tienda-a')
        self.tienda_b, _ = crear_empresa_con_dueno('tienda-b')

    def url(self, nombre, empresa=None):
        return reverse(nombre, args=[(empresa or self.tienda_a).slug])

    def registrar(self, empresa=None, **extra):
        datos = {'nombre': 'Ana Pérez', 'telefono': '0991234567', 'email': 'ana@example.com',
                 'cedula': '0102030405', 'password': CLAVE}  # T8: la cédula es obligatoria
        datos.update(extra)
        return self.client.post(self.url('tienda_registro', empresa), datos)

    def ingresar(self, empresa=None, email='ana@example.com', password=CLAVE):
        return self.client.post(self.url('tienda_ingresar', empresa), {'usuario': email, 'password': password})  # T8: cédula o correo


class RegistroTests(Base):
    def test_registrarse_crea_la_cuenta_de_esa_tienda_con_la_clave_cifrada_y_deja_la_sesion_abierta(self):
        respuesta = self.registrar()
        self.assertRedirects(respuesta, reverse('tienda_publica', args=['tienda-a']), fetch_redirect_response=False)
        cuenta = CuentaCliente.objects.get()
        self.assertEqual((cuenta.empresa, cuenta.email, cuenta.nombre), (self.tienda_a, 'ana@example.com', 'Ana Pérez'))
        self.assertNotEqual(cuenta.password, CLAVE)
        self.assertTrue(check_password(CLAVE, cuenta.password))
        self.assertEqual(self.client.session[f'tienda_cliente_{self.tienda_a.pk}'], cuenta.pk)

    def test_el_mismo_correo_en_la_misma_tienda_se_rechaza_sin_importar_mayusculas(self):
        self.registrar()
        self.client.logout()
        respuesta = self.registrar(email='ANA@Example.com')
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Ya existe una cuenta con este correo en esta tienda.')
        self.assertEqual(CuentaCliente.objects.count(), 1)

    def test_el_mismo_correo_en_otra_tienda_es_otra_cuenta(self):
        self.registrar()
        self.registrar(empresa=self.tienda_b)
        self.assertEqual(CuentaCliente.objects.filter(email='ana@example.com').count(), 2)
        self.assertEqual(set(CuentaCliente.objects.values_list('empresa__slug', flat=True)), {'tienda-a', 'tienda-b'})

    def test_datos_minimos_obligatorios_y_clave_corta(self):
        for campo in ('nombre', 'telefono', 'email', 'password'):
            with self.subTest(campo=campo):
                respuesta = self.registrar(**{campo: ''})
                self.assertEqual(respuesta.status_code, 200)
        respuesta = self.registrar(password='corta')
        self.assertContains(respuesta, 'La contraseña debe tener al menos 8 caracteres.')
        self.assertFalse(CuentaCliente.objects.exists())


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

    def test_sin_el_modulo_tienda_no_hay_registro_ni_ingreso(self):
        cerrada, _ = crear_empresa_con_dueno('cerrada', plan=plan_con_modulos('ventas'))
        for nombre in ('tienda_registro', 'tienda_ingresar'):
            with self.subTest(vista=nombre):
                self.assertEqual(self.client.get(self.url(nombre, cerrada)).status_code, 404)
        self.registrar(empresa=cerrada)
        self.assertFalse(CuentaCliente.objects.filter(empresa=cerrada).exists())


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
