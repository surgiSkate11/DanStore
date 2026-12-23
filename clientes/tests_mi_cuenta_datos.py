"""Tienda T4d (S4, LOPDP): en «Mi cuenta» el cliente corrige, revoca, descarga y elimina sus datos."""
import json
from decimal import Decimal
from unittest import mock

from django.contrib.auth.hashers import is_password_usable
from django.core.cache import caches
from django.test import Client, TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno
from ventas.models import RegistroAuditoria, Venta

from . import consentimientos
from .cuentas import crear_cuenta
from .models import Cliente, ConsentimientoCliente, CuentaCliente

CLAVE = 'Clave-segura-123'


class MiCuentaBase(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, _ = crear_empresa_con_dueno('datos-a')
        self.otra, _ = crear_empresa_con_dueno('datos-b')
        self.cuenta = crear_cuenta(self.empresa, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE,
                                   cedula='0102030405')
        self.ajena = crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE,
                                  cedula='0102030405')
        self.enviados = []
        parche = mock.patch('clientes.verificacion.enviar_transaccional',
                            side_effect=lambda c, d, ctx: self.enviados.append((c, d, ctx)) or True)
        parche.start()
        self.addCleanup(parche.stop)
        self.url = reverse('tienda_mi_cuenta', args=[self.empresa.slug])
        self.url_datos = reverse('tienda_mis_datos', args=[self.empresa.slug])
        self.ingresar(self.client)

    def ingresar(self, cliente, empresa=None):
        cliente.post(reverse('tienda_ingresar', args=[(empresa or self.empresa).slug]),
                     {'usuario': 'ana@example.com', 'password': CLAVE})

    def post(self, **datos):
        return self.client.post(self.url, datos, follow=True)

    def venta(self, cuenta, empresa, nombre='Ana Pérez'):
        cliente = Cliente.objects.create(nombre=nombre, ruc_cedula=f'09{Cliente.objects.count():08d}')
        return Venta.objects.create(empresa=empresa, cliente=cliente, canal='tienda', estado='pendiente_pago',
                                    metodo_pago='transferencia', nombre_cliente=nombre,
                                    telefono_contacto='0991234567', cuenta_cliente=cuenta, total=Decimal('10.00'))


class CorregirDatosTests(MiCuentaBase):
    def test_la_pagina_ofrece_las_cuatro_acciones(self):
        pagina = self.client.get(self.url)
        for esperado in ['name="nombre"', 'name="telefono"', 'name="acepta_promociones"', self.url_datos,
                         'name="confirmar"']:
            self.assertContains(pagina, esperado)
        self.assertNotContains(pagina, 'checked')  # las promociones nunca vienen marcadas

    def test_corregir_nombre_y_telefono(self):
        respuesta = self.post(accion='actualizar_datos', nombre='  Ana   María Pérez ', telefono='099 876 5432')
        self.assertContains(respuesta, 'Tus datos quedaron actualizados.')
        self.cuenta.refresh_from_db()
        self.assertEqual((self.cuenta.nombre, self.cuenta.telefono, self.cuenta.email),
                         ('Ana María Pérez', '0998765432', 'ana@example.com'))

    def test_datos_invalidos_no_cambian_nada(self):
        for extra in ({'nombre': ''}, {'nombre': 'A'}, {'telefono': 'abc'}, {'telefono': ''}):
            datos = {'accion': 'actualizar_datos', 'nombre': 'Otro Nombre', 'telefono': '0998765432', **extra}
            respuesta = self.post(**datos)
            self.assertContains(respuesta, 'No pudimos guardar tus datos')
            self.cuenta.refresh_from_db()
            self.assertEqual((self.cuenta.nombre, self.cuenta.telefono), ('Ana Pérez', '0991234567'))

    def test_no_toca_la_cuenta_de_otra_tienda(self):
        self.post(accion='actualizar_datos', nombre='Nuevo Nombre', telefono='0998765432')
        self.ajena.refresh_from_db()
        self.assertEqual(self.ajena.nombre, 'Ana Pérez')

    def test_cambiar_el_correo_pide_un_codigo_nuevo_y_queda_sin_verificar(self):
        self.post(accion='enviar_codigo', email='nuevo@example.com')
        self.cuenta.refresh_from_db()
        self.assertEqual((self.cuenta.email, self.cuenta.email_verificado_en), ('nuevo@example.com', None))
        self.assertEqual([(e[0], e[1]) for e in self.enviados], [('verificacion_correo', 'nuevo@example.com')])


class PromocionesTests(MiCuentaBase):
    def test_otorgar_y_revocar_promociones_y_sorteos_conserva_el_historial(self):
        self.assertContains(self.post(accion='promociones', acepta_promociones='on'), 'Activaste')
        for finalidad in ('promociones', 'sorteos_ranking'):
            self.assertTrue(consentimientos.vigente(self.cuenta, finalidad))
        self.assertContains(self.client.get(self.url), 'checked')
        self.assertContains(self.post(accion='promociones'), 'Dejaste de recibir')
        for finalidad in ('promociones', 'sorteos_ranking'):
            self.assertFalse(consentimientos.vigente(self.cuenta, finalidad))
        self.assertEqual(ConsentimientoCliente.objects.filter(cuenta=self.cuenta).count(), 2)

    def test_repetir_la_misma_opcion_no_duplica_filas(self):
        self.post(accion='promociones', acepta_promociones='on')
        self.post(accion='promociones', acepta_promociones='on')
        self.assertEqual(ConsentimientoCliente.objects.filter(cuenta=self.cuenta).count(), 2)

    def test_guarda_version_y_empresa(self):
        self.post(accion='promociones', acepta_promociones='on')
        fila = ConsentimientoCliente.objects.get(finalidad='promociones')
        self.assertEqual((fila.empresa, fila.version), (self.empresa, consentimientos.VERSION_TEXTOS))


class DescargarDatosTests(MiCuentaBase):
    def test_sin_sesion_se_pide_ingresar(self):
        respuesta = Client().get(self.url_datos)
        self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]),
                             fetch_redirect_response=False)

    def test_el_json_trae_cuenta_consentimientos_y_pedidos_de_esta_tienda(self):
        consentimientos.otorgar(self.cuenta, 'terminos_privacidad', '203.0.113.5')
        propia = self.venta(self.cuenta, self.empresa)
        self.venta(self.ajena, self.otra)
        respuesta = self.client.get(self.url_datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('attachment; filename="mis-datos-datos-a.json"', respuesta['Content-Disposition'])
        datos = json.loads(respuesta.content)
        self.assertEqual((datos['cuenta']['nombre'], datos['cuenta']['correo'], datos['cuenta']['cedula']),
                         ('Ana Pérez', 'ana@example.com', '0102030405'))
        self.assertEqual([c['finalidad'] for c in datos['consentimientos']], ['terminos_privacidad'])
        self.assertEqual([p['numero'] for p in datos['pedidos']], [propia.numero_factura])
        self.assertEqual(datos['tienda'], self.empresa.nombre)

    def test_no_incluye_contrasena_ni_codigos(self):
        texto = self.client.get(self.url_datos).content.decode()
        for secreto in ('pbkdf2', 'password', 'codigo_verificacion', 'huella'):
            self.assertNotIn(secreto, texto)

    def test_la_descarga_queda_en_la_auditoria_sin_datos_personales(self):
        self.client.get(self.url_datos)
        fila = RegistroAuditoria.objects.get(accion='cuenta_cliente_datos_descargados')
        self.assertEqual(fila.empresa, self.empresa)
        self.assertNotIn('ana@example.com', f'{fila.descripcion} {fila.datos}')


class EliminarCuentaTests(MiCuentaBase):
    def test_sin_confirmar_no_se_borra_nada(self):
        for confirmar in ('', 'no', 'eliminar ya'):
            respuesta = self.post(accion='eliminar', confirmar=confirmar)
            self.assertContains(respuesta, 'Escribe ELIMINAR para confirmar')
        self.cuenta.refresh_from_db()
        self.assertEqual((self.cuenta.nombre, self.cuenta.activa), ('Ana Pérez', True))

    def test_eliminar_anonimiza_cierra_la_sesion_y_conserva_las_ventas(self):
        venta = self.venta(self.cuenta, self.empresa)
        consentimientos.otorgar(self.cuenta, 'promociones')
        respuesta = self.client.post(self.url, {'accion': 'eliminar', 'confirmar': 'ELIMINAR'})
        self.assertRedirects(respuesta, reverse('tienda_publica', args=[self.empresa.slug]),
                             fetch_redirect_response=False)
        self.cuenta.refresh_from_db()
        self.assertEqual((self.cuenta.nombre, self.cuenta.email, self.cuenta.telefono, self.cuenta.cedula,
                          self.cuenta.activa, self.cuenta.codigo_referido), ('Cliente eliminado', '', '', '', False, ''))
        self.assertFalse(is_password_usable(self.cuenta.password))
        self.assertNotIn(f'tienda_cliente_{self.empresa.pk}', self.client.session)
        self.assertTrue(Venta.objects.filter(pk=venta.pk).exists())
        self.assertFalse(consentimientos.vigente(self.cuenta, 'promociones'))
        self.assertTrue(ConsentimientoCliente.objects.filter(cuenta=self.cuenta).exists())  # historial intacto

    def test_la_cuenta_eliminada_no_ingresa_y_el_correo_queda_libre(self):
        self.client.post(self.url, {'accion': 'eliminar', 'confirmar': 'ELIMINAR'})
        respuesta = Client().post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                                  {'usuario': 'ana@example.com', 'password': CLAVE})
        self.assertContains(respuesta, 'Usuario o contraseña incorrectos.')
        crear_cuenta(self.empresa, 'Ana Nueva', '0990000000', 'ana@example.com', CLAVE, cedula='0102030405')

    def test_no_toca_la_cuenta_de_otra_tienda(self):
        self.client.post(self.url, {'accion': 'eliminar', 'confirmar': 'ELIMINAR'})
        self.ajena.refresh_from_db()
        self.assertEqual((self.ajena.nombre, self.ajena.email, self.ajena.activa), ('Ana Pérez', 'ana@example.com', True))

    def test_la_auditoria_no_lleva_datos_personales(self):
        self.client.post(self.url, {'accion': 'eliminar', 'confirmar': 'ELIMINAR'})
        fila = RegistroAuditoria.objects.get(accion='cuenta_cliente_eliminada')
        self.assertEqual((fila.empresa, fila.objeto_id), (self.empresa, self.cuenta.pk))
        texto = f'{fila.descripcion} {fila.datos}'
        for personal in ('Ana', 'ana@example.com', '0991234567', '0102030405'):
            self.assertNotIn(personal, texto)

    def test_una_cuenta_eliminada_no_puede_eliminarse_otra_vez(self):
        self.client.post(self.url, {'accion': 'eliminar', 'confirmar': 'ELIMINAR'})
        self.assertRedirects(self.client.post(self.url, {'accion': 'eliminar', 'confirmar': 'ELIMINAR'}),
                             reverse('tienda_ingresar', args=[self.empresa.slug]), fetch_redirect_response=False)
        self.assertEqual(RegistroAuditoria.objects.filter(accion='cuenta_cliente_eliminada').count(), 1)
