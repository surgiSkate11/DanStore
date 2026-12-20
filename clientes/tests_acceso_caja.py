"""Tienda T8 (S12, S13): el cajero da acceso a la tienda con la cédula y un código de activación en la factura.

El código no es una contraseña: es de un solo uso, vence en 7 días y solo sirve para que el cliente cree la suya.
Ninguno de los dos caminos (cajero o registro en la tienda) crea cuentas duplicadas.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.messages import get_messages
from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from ventas.models import RegistroAuditoria, Venta

from .cuentas import crear_cuenta
from .models import Cliente, CuentaCliente

CLAVE = 'Clave-segura-123'
CEDULA = '0912345678'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, self.dueno = crear_empresa_con_dueno('caja-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('caja-b')
        self.cliente = Cliente.objects.create(nombre='Luis Mora', ruc_cedula=CEDULA, telefono='0991112222')
        self.cliente.empresas.add(self.empresa)
        self.client.force_login(self.dueno)

    def mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def dar_acceso(self, cliente=None, **extra):
        return self.client.post(reverse('dar_acceso_tienda', args=[(cliente or self.cliente).pk]), extra)

    def cuenta(self, empresa=None):
        return CuentaCliente.objects.get(empresa=empresa or self.empresa, cedula=CEDULA)

    def activar(self, codigo, empresa=None, cedula=CEDULA, clave=CLAVE, repetir=None):
        self.client.logout()
        return self.client.post(reverse('tienda_activar', args=[(empresa or self.empresa).slug]), {
            'cedula': cedula, 'codigo': codigo, 'password': clave, 'password2': repetir or clave})


class AltaPorElCajeroTests(Base):
    def test_el_cajero_crea_la_cuenta_con_la_cedula_y_un_codigo_que_vence_en_7_dias(self):
        respuesta = self.dar_acceso()
        self.assertEqual(respuesta.status_code, 302)
        cuenta = self.cuenta()
        self.assertEqual((cuenta.origen, cuenta.nombre, cuenta.email, cuenta.cliente), ('cajero', 'Luis Mora', '', self.cliente))
        self.assertFalse(cuenta.tiene_contrasena)
        self.assertRegex(cuenta.codigo_activacion, r'^[A-Z2-9]{8}$')
        self.assertAlmostEqual(cuenta.codigo_vence, timezone.now() + timedelta(days=7), delta=timedelta(minutes=1))
        self.assertTrue(any('Acceso a la tienda listo' in m for m in self.mensajes(respuesta)))
        self.assertTrue(RegistroAuditoria.objects.filter(empresa=self.empresa, accion='acceso_tienda').exists())

    def test_el_codigo_se_guarda_cifrado(self):
        from django.db import connection
        self.dar_acceso()
        cuenta = self.cuenta()
        with connection.cursor() as cursor:
            cursor.execute('SELECT codigo_activacion FROM clientes_cuentacliente WHERE id = %s', [cuenta.pk])
            crudo = cursor.fetchone()[0]
        self.assertNotIn(cuenta.codigo_activacion, crudo)

    def test_dar_acceso_otra_vez_reusa_la_cuenta_y_anula_el_codigo_anterior(self):
        self.dar_acceso()
        viejo = self.cuenta().codigo_activacion
        self.dar_acceso()
        self.assertEqual(CuentaCliente.objects.filter(empresa=self.empresa).count(), 1)
        nuevo = self.cuenta().codigo_activacion
        self.assertNotEqual(viejo, nuevo)
        self.assertContains(self.activar(viejo), 'La cédula o el código no son correctos, o el código venció.')

    def test_si_ya_tiene_una_cuenta_activa_no_se_crea_otra_ni_se_cambia_su_clave(self):
        crear_cuenta(self.empresa, 'Luis Mora', '0991112222', 'luis@example.com', CLAVE, cedula=CEDULA)
        respuesta = self.dar_acceso()
        self.assertEqual(CuentaCliente.objects.filter(empresa=self.empresa).count(), 1)
        cuenta = self.cuenta()
        self.assertTrue(cuenta.tiene_contrasena)
        self.assertEqual(cuenta.codigo_activacion, '')
        self.assertIn('Este cliente ya tiene una cuenta activa en la tienda.', self.mensajes(respuesta))

    def test_la_factura_muestra_el_codigo_y_no_una_contrasena(self):
        self.dar_acceso()
        codigo = self.cuenta().codigo_activacion
        venta = Venta.objects.create(empresa=self.empresa, cliente=self.cliente, total=Decimal('10'),
                                     ruc_cliente=CEDULA)
        html = self.client.get(reverse('factura_pdf', args=[venta.pk]), {'html': '1'}).content.decode()
        self.assertIn(f'{codigo[:4]}-{codigo[4:]}', html)
        self.assertIn(reverse('tienda_activar', args=[self.empresa.slug]), html)
        self.assertNotIn('Contraseña:', html)
        # Una vez activada, la factura (o su reimpresión) ya no trae el código.
        self.activar(codigo)
        self.client.force_login(self.dueno)
        html = self.client.get(reverse('factura_pdf', args=[venta.pk]), {'html': '1'}).content.decode()
        self.assertNotIn(f'{codigo[:4]}-{codigo[4:]}', html)


class PermisosYAislamientoTests(Base):
    def test_un_cliente_de_otra_empresa_da_404_y_no_crea_nada(self):
        ajeno = Cliente.objects.create(nombre='Ajeno', ruc_cedula='1712345678')
        ajeno.empresas.add(self.otra)
        self.assertEqual(self.dar_acceso(ajeno).status_code, 404)
        self.assertFalse(CuentaCliente.objects.exists())

    def test_sin_el_modulo_tienda_en_el_plan_no_se_da_acceso(self):
        empresa, dueno = crear_empresa_con_dueno('caja-sin', plan=plan_con_modulos('clientes', 'ventas'))
        self.cliente.empresas.add(empresa)
        self.client.force_login(dueno)
        respuesta = self.dar_acceso()
        self.assertIn('Tu plan no incluye la tienda en línea.', self.mensajes(respuesta))
        self.assertFalse(CuentaCliente.objects.filter(empresa=empresa).exists())

    def test_el_consumidor_final_no_recibe_cuenta(self):
        final = Cliente.objects.create(nombre='CONSUMIDOR FINAL', ruc_cedula='9999999999999')
        final.empresas.add(self.empresa)
        respuesta = self.dar_acceso(final)
        self.assertIn('El consumidor final no puede tener cuenta.', self.mensajes(respuesta))
        self.assertFalse(CuentaCliente.objects.exists())

    def test_por_get_no_se_da_acceso(self):
        self.assertEqual(self.client.get(reverse('dar_acceso_tienda', args=[self.cliente.pk])).status_code, 405)
        self.assertFalse(CuentaCliente.objects.exists())


class ActivacionTests(Base):
    def setUp(self):
        super().setUp()
        self.dar_acceso()
        self.codigo = self.cuenta().codigo_activacion

    def test_activar_con_la_cedula_y_el_codigo_crea_su_contrasena_y_abre_la_sesion(self):
        respuesta = self.activar(f'{self.codigo[:4].lower()}-{self.codigo[4:]}')  # sin importar guion ni mayúsculas
        self.assertEqual(respuesta.status_code, 302)
        cuenta = self.cuenta()
        self.assertTrue(cuenta.tiene_contrasena)
        self.assertEqual(cuenta.codigo_activacion, '')
        self.assertEqual(self.client.session[f'tienda_cliente_{self.empresa.pk}'], cuenta.pk)

    def test_el_codigo_es_de_un_solo_uso(self):
        self.activar(self.codigo)
        respuesta = self.activar(self.codigo, clave='Otra-clave-456')
        self.assertContains(respuesta, 'La cédula o el código no son correctos, o el código venció.')

    def test_codigo_vencido_no_sirve(self):
        CuentaCliente.objects.filter(pk=self.cuenta().pk).update(codigo_vence=timezone.now() - timedelta(minutes=1))
        self.assertContains(self.activar(self.codigo), 'La cédula o el código no son correctos, o el código venció.')
        self.assertFalse(self.cuenta().tiene_contrasena)

    def test_cinco_intentos_fallidos_anulan_el_codigo(self):
        for _ in range(5):
            self.activar('ZZZZZZZZ')
        caches['ratelimit'].clear()
        self.assertContains(self.activar(self.codigo), 'La cédula o el código no son correctos, o el código venció.')
        self.assertFalse(self.cuenta().tiene_contrasena)

    def test_las_claves_tienen_que_coincidir_y_tener_8_caracteres(self):
        self.assertContains(self.activar(self.codigo, repetir='Distinta-123'), 'Las contraseñas no coinciden.')
        self.assertContains(self.activar(self.codigo, clave='corta'), 'La contraseña debe tener al menos 8 caracteres.')
        self.assertFalse(self.cuenta().tiene_contrasena)

    def test_el_codigo_de_una_tienda_no_sirve_en_otra(self):
        self.assertContains(self.activar(self.codigo, empresa=self.otra),
                            'La cédula o el código no son correctos, o el código venció.')


class SinDuplicadosYIngresoTests(Base):
    def registrar(self, **extra):
        datos = {'nombre': 'Luis Mora', 'telefono': '0991112222', 'cedula': CEDULA, 'email': 'luis@example.com',
                 'password': CLAVE}
        datos.update(extra)
        self.client.logout()
        return self.client.post(reverse('tienda_registro', args=[self.empresa.slug]), datos)

    def test_registrarse_con_la_cedula_de_una_cuenta_creada_en_caja_pide_activarla(self):
        self.dar_acceso()
        respuesta = self.registrar()
        self.assertContains(respuesta, 'Ya tienes una cuenta creada en el local: actívala con el código de tu factura')
        self.assertEqual(CuentaCliente.objects.filter(empresa=self.empresa).count(), 1)

    def test_registrarse_con_una_cedula_ya_registrada_se_rechaza(self):
        self.registrar()
        respuesta = self.registrar(email='otro@example.com')
        self.assertContains(respuesta, 'Ya existe una cuenta con esta cédula en esta tienda.')
        self.assertEqual(CuentaCliente.objects.filter(empresa=self.empresa).count(), 1)

    def test_la_cedula_es_obligatoria_y_valida_al_registrarse(self):
        for cedula in ('', 'abc', '9999999999'):
            with self.subTest(cedula=cedula):
                self.assertEqual(self.registrar(cedula=cedula).status_code, 200)
        self.assertFalse(CuentaCliente.objects.exists())

    def test_se_ingresa_con_la_cedula_o_con_el_correo(self):
        self.registrar()
        url = reverse('tienda_ingresar', args=[self.empresa.slug])
        for usuario in (CEDULA, 'LUIS@example.com'):
            with self.subTest(usuario=usuario):
                self.client.logout()
                self.assertEqual(self.client.post(url, {'usuario': usuario, 'password': CLAVE}).status_code, 302)
        self.client.logout()
        self.assertContains(self.client.post(url, {'usuario': CEDULA, 'password': 'mala-clave-1'}),
                            'Usuario o contraseña incorrectos.')

    def test_una_cuenta_sin_activar_no_entra_con_ninguna_clave(self):
        self.dar_acceso()
        self.client.logout()
        respuesta = self.client.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                                     {'usuario': CEDULA, 'password': ''})
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn(f'tienda_cliente_{self.empresa.pk}', self.client.session)

