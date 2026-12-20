"""Tienda T8/T9 (S12-S14): las cuentas de la tienda las crea el personal; el cliente entra con su cédula y una
clave temporal (un solo uso, vence en 7 días, impresa en la factura) y en su primer acceso crea su contraseña.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.messages import get_messages
from django.core.cache import caches
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from ventas.models import RegistroAuditoria, Venta

from .cuentas import crear_cuenta, formatear_codigo
from .models import Cliente, CuentaCliente

CLAVE = 'Clave-segura-123'
CEDULA = '0912345678'
ERROR_INGRESO = 'Usuario o contraseña incorrectos.'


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

    def ingresar(self, clave, empresa=None, usuario=CEDULA):
        self.client.logout()
        return self.client.post(reverse('tienda_ingresar', args=[(empresa or self.empresa).slug]),
                                {'usuario': usuario, 'password': clave})

    def crear_contrasena(self, clave=CLAVE, repetir=None, empresa=None):
        return self.client.post(reverse('tienda_activar', args=[(empresa or self.empresa).slug]),
                                {'password': clave, 'password2': repetir or clave})

    def primer_acceso(self, codigo, clave=CLAVE):
        self.ingresar(codigo)
        return self.crear_contrasena(clave)


class AltaPorElCajeroTests(Base):
    def test_el_cajero_crea_la_cuenta_con_la_cedula_y_una_clave_temporal_de_7_dias(self):
        respuesta = self.dar_acceso()
        self.assertEqual(respuesta.status_code, 302)
        cuenta = self.cuenta()
        self.assertEqual((cuenta.origen, cuenta.nombre, cuenta.email, cuenta.cliente), ('cajero', 'Luis Mora', '', self.cliente))
        self.assertFalse(cuenta.tiene_contrasena)
        self.assertRegex(cuenta.codigo_activacion, r'^[A-HJKMNP-Z2-9]{8}$')
        self.assertAlmostEqual(cuenta.codigo_vence, timezone.now() + timedelta(days=7), delta=timedelta(minutes=1))
        self.assertIn(f'Acceso a la tienda listo. Usuario: la cédula del cliente. Clave temporal: '
                      f'{formatear_codigo(cuenta.codigo_activacion)} (vence el '
                      f'{timezone.localtime(cuenta.codigo_vence):%d/%m/%Y}). Sale impresa en su factura.',
                      self.mensajes(respuesta))
        registro = RegistroAuditoria.objects.get(empresa=self.empresa, accion='acceso_tienda')
        self.assertNotIn(cuenta.codigo_activacion, str(registro.datos) + registro.descripcion)

    def test_la_clave_temporal_se_guarda_cifrada(self):
        from django.db import connection
        self.dar_acceso()
        cuenta = self.cuenta()
        with connection.cursor() as cursor:
            cursor.execute('SELECT codigo_activacion FROM clientes_cuentacliente WHERE id = %s', [cuenta.pk])
            crudo = cursor.fetchone()[0]
        self.assertNotIn(cuenta.codigo_activacion, crudo)

    def test_dar_acceso_otra_vez_reusa_la_cuenta_y_anula_la_clave_anterior(self):
        self.dar_acceso()
        viejo = self.cuenta().codigo_activacion
        self.dar_acceso()
        self.assertEqual(CuentaCliente.objects.filter(empresa=self.empresa).count(), 1)
        nuevo = self.cuenta().codigo_activacion
        self.assertNotEqual(viejo, nuevo)
        self.assertContains(self.ingresar(viejo), ERROR_INGRESO)

    def test_la_factura_trae_la_clave_temporal_y_no_una_contrasena(self):
        self.dar_acceso()
        codigo = self.cuenta().codigo_activacion
        venta = Venta.objects.create(empresa=self.empresa, cliente=self.cliente, total=Decimal('10'), ruc_cliente=CEDULA)
        html = self.client.get(reverse('factura_pdf', args=[venta.pk]), {'html': '1'}).content.decode()
        self.assertIn(formatear_codigo(codigo), html)
        self.assertIn(reverse('tienda_ingresar', args=[self.empresa.slug]), html)
        self.assertNotIn('Contraseña:', html)
        self.primer_acceso(codigo)
        self.client.force_login(self.dueno)
        html = self.client.get(reverse('factura_pdf', args=[venta.pk]), {'html': '1'}).content.decode()
        self.assertNotIn(formatear_codigo(codigo), html)  # usada: la reimpresión ya no la muestra

    def test_la_factura_que_se_envia_por_correo_no_lleva_la_clave(self):
        from ventas.factura_correo import enviar_factura
        from unittest import mock
        self.dar_acceso()
        codigo = self.cuenta().codigo_activacion
        cuenta = crear_cuenta(self.empresa, 'Otro', '', 'otro@example.com', CLAVE, cedula='1712345678')
        venta = Venta.objects.create(empresa=self.empresa, cliente=self.cliente, total=Decimal('10'),
                                     ruc_cliente=CEDULA, cuenta_cliente=cuenta)
        with mock.patch('ventas.factura_correo.enviar_correo_saas', return_value=1) as enviar:
            enviar_factura(venta)
        self.assertNotIn(formatear_codigo(codigo), enviar.call_args.kwargs['html_message'])


class GestionPorElCajeroTests(Base):
    def test_la_ficha_muestra_el_estado_de_la_cuenta(self):
        url = reverse('detalle_cliente', args=[self.cliente.pk])
        self.assertContains(self.client.get(url), 'Sin cuenta en la tienda')
        self.dar_acceso()
        self.assertContains(self.client.get(url), 'Pendiente de activar')
        self.primer_acceso(self.cuenta().codigo_activacion)
        self.client.force_login(self.dueno)
        respuesta = self.client.get(url)
        self.assertContains(respuesta, 'Cuenta activa')
        self.assertContains(respuesta, 'Clave temporal nueva')

    def test_recuperar_el_acceso_con_una_clave_temporal_nueva_sin_bloquear_la_actual(self):
        self.dar_acceso()
        self.primer_acceso(self.cuenta().codigo_activacion)
        self.client.force_login(self.dueno)
        respuesta = self.dar_acceso()
        self.assertTrue(any(m.startswith('Clave temporal nueva lista.') for m in self.mensajes(respuesta)))
        temporal = self.cuenta().codigo_activacion
        self.assertTrue(self.cuenta().tiene_contrasena)  # la clave temporal no borra su contraseña actual
        self.primer_acceso(temporal, clave='Nueva-clave-789')
        self.assertContains(self.ingresar(CLAVE), ERROR_INGRESO)
        self.assertEqual(self.ingresar('Nueva-clave-789').status_code, 302)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='acceso_tienda_restablecido').exists())

    def test_desactivar_y_reactivar_el_acceso(self):
        self.dar_acceso()
        self.primer_acceso(self.cuenta().codigo_activacion)
        self.client.force_login(self.dueno)
        url = reverse('estado_acceso_tienda', args=[self.cliente.pk])
        self.client.post(url, {'activa': '0'})
        self.assertFalse(self.cuenta().activa)
        self.assertContains(self.ingresar(CLAVE), ERROR_INGRESO)
        self.client.force_login(self.dueno)
        self.client.post(url, {'activa': '1'})
        self.assertEqual(self.ingresar(CLAVE).status_code, 302)

    def test_otra_empresa_no_gestiona_la_cuenta(self):
        self.dar_acceso()
        self.client.force_login(self.dueno_otra)
        self.assertEqual(self.client.post(reverse('estado_acceso_tienda', args=[self.cliente.pk]),
                                          {'activa': '0'}).status_code, 404)
        self.assertTrue(self.cuenta().activa)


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

    def test_un_empleado_sin_permiso_de_crear_clientes_no_da_acceso(self):
        from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
        from django.contrib.auth.models import User
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Solo ver', permisos_detallados={'clientes': ['ver']})
        cargo.modulos_permitidos.add(ModuloSaaS.objects.get(codigo='clientes'))
        empleado = User.objects.create_user('cajero-ver', password=CLAVE)
        UserProfile.objects.update_or_create(user=empleado, defaults={'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo})
        self.client.force_login(empleado)
        self.dar_acceso()
        self.assertFalse(CuentaCliente.objects.exists())

    def test_el_consumidor_final_no_recibe_cuenta(self):
        final = Cliente.objects.create(nombre='CONSUMIDOR FINAL', ruc_cedula='9999999999999')
        final.empresas.add(self.empresa)
        respuesta = self.dar_acceso(final)
        self.assertIn('El consumidor final no puede tener cuenta.', self.mensajes(respuesta))
        self.assertFalse(CuentaCliente.objects.exists())

    def test_por_get_no_se_da_acceso(self):
        self.assertEqual(self.client.get(reverse('dar_acceso_tienda', args=[self.cliente.pk])).status_code, 405)
        self.assertFalse(CuentaCliente.objects.exists())

    def test_la_misma_cedula_es_una_sola_cuenta_por_tienda_y_otra_en_otra_tienda(self):
        crear_cuenta(self.empresa, 'Luis', '', '', CLAVE, cedula=CEDULA)
        with self.assertRaises(IntegrityError), transaction.atomic():
            crear_cuenta(self.empresa, 'Luis bis', '', '', CLAVE, cedula=CEDULA)
        crear_cuenta(self.otra, 'Luis', '', '', CLAVE, cedula=CEDULA)
        self.assertEqual(CuentaCliente.objects.filter(cedula=CEDULA).count(), 2)


class PrimerAccesoTests(Base):
    def setUp(self):
        super().setUp()
        self.dar_acceso()
        self.codigo = self.cuenta().codigo_activacion

    def test_con_la_cedula_y_la_clave_temporal_pide_crear_su_contrasena_y_luego_entra(self):
        respuesta = self.ingresar(f'{self.codigo[:4].lower()}-{self.codigo[4:]}')  # sin importar guion ni mayúsculas
        self.assertRedirects(respuesta, reverse('tienda_activar', args=[self.empresa.slug]), fetch_redirect_response=False)
        self.assertNotIn(f'tienda_cliente_{self.empresa.pk}', self.client.session)  # aún no entró
        respuesta = self.crear_contrasena()
        self.assertEqual(respuesta.status_code, 302)
        cuenta = self.cuenta()
        self.assertTrue(cuenta.tiene_contrasena)
        self.assertEqual(cuenta.codigo_activacion, '')
        self.assertEqual(self.client.session[f'tienda_cliente_{self.empresa.pk}'], cuenta.pk)
        self.assertEqual(self.ingresar(CLAVE).status_code, 302)

    def test_crear_contrasena_sin_pasar_por_el_ingreso_no_sirve(self):
        self.client.logout()
        respuesta = self.crear_contrasena()
        self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]), fetch_redirect_response=False)
        self.assertFalse(self.cuenta().tiene_contrasena)

    def test_la_clave_temporal_es_de_un_solo_uso(self):
        self.primer_acceso(self.codigo)
        self.assertContains(self.ingresar(self.codigo), ERROR_INGRESO)

    def test_una_clave_temporal_vencida_no_sirve(self):
        CuentaCliente.objects.filter(pk=self.cuenta().pk).update(codigo_vence=timezone.now() - timedelta(minutes=1))
        self.assertContains(self.ingresar(self.codigo), ERROR_INGRESO)
        self.assertFalse(self.cuenta().tiene_contrasena)

    def test_cinco_intentos_fallidos_anulan_la_clave_temporal(self):
        for _ in range(5):
            self.ingresar('ZZZZZZZZ')
        caches['ratelimit'].clear()
        self.assertContains(self.ingresar(self.codigo), ERROR_INGRESO)
        self.assertFalse(self.cuenta().tiene_contrasena)

    def test_las_claves_tienen_que_coincidir_y_tener_8_caracteres(self):
        self.ingresar(self.codigo)
        self.assertContains(self.crear_contrasena(repetir='Distinta-123'), 'Las contraseñas no coinciden.')
        self.assertContains(self.crear_contrasena(clave='corta'), 'La contraseña debe tener al menos 8 caracteres.')
        self.assertFalse(self.cuenta().tiene_contrasena)

    def test_la_clave_temporal_de_una_tienda_no_sirve_en_otra(self):
        self.assertContains(self.ingresar(self.codigo, empresa=self.otra), ERROR_INGRESO)

    def test_una_cuenta_sin_activar_no_entra_con_una_clave_vacia(self):
        respuesta = self.ingresar('')
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn(f'tienda_cliente_{self.empresa.pk}', self.client.session)

    def test_se_ingresa_con_la_cedula_o_con_el_correo(self):
        self.primer_acceso(self.codigo)
        CuentaCliente.objects.filter(pk=self.cuenta().pk).update(email='luis@example.com')
        for usuario in (CEDULA, 'LUIS@example.com'):
            with self.subTest(usuario=usuario):
                self.assertEqual(self.ingresar(CLAVE, usuario=usuario).status_code, 302)


class RegresionesDeLaVerificacionTests(Base):
    def test_una_clave_temporal_con_acentos_o_simbolos_da_el_mensaje_generico_y_no_500(self):
        self.dar_acceso()
        for rara in ('ÉÑÑÉ1234', '²²²²²²²²', 'ª' * 40):
            with self.subTest(clave=rara[:6]):
                respuesta = self.ingresar(rara)
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, ERROR_INGRESO)

    def test_la_cedula_con_espacios_guiones_o_minusculas_es_la_misma_cuenta(self):
        pasaporte = Cliente.objects.create(nombre='Ana Turista', ruc_cedula='ab-123 45')
        pasaporte.empresas.add(self.empresa)
        self.dar_acceso(pasaporte)
        cuenta = CuentaCliente.objects.get(empresa=self.empresa, origen='cajero')
        self.assertEqual(cuenta.cedula, 'AB12345')
        with self.assertRaises(IntegrityError), transaction.atomic():
            crear_cuenta(self.empresa, 'Otra', '', '', CLAVE, cedula='AB 12345')
        respuesta = self.ingresar(cuenta.codigo_activacion, usuario='ab12345')
        self.assertRedirects(respuesta, reverse('tienda_activar', args=[self.empresa.slug]), fetch_redirect_response=False)


class AccesoAutomaticoTests(Base):
    """Tienda T10: la cuenta se crea sola al registrar al cliente o al venderle; nunca se regeneran claves de más."""

    def vender(self, cliente=None, sin_datos=False):
        import uuid
        from productos.models import Producto, TipoProducto
        tipo, _ = TipoProducto.objects.get_or_create(empresa=self.empresa, nombre='Pan')
        producto = Producto.objects.create(empresa=self.empresa, nombre=f'Pan {uuid.uuid4().hex[:6]}',
                                           tipo_producto=tipo, precio=Decimal('2.00'), stock=5, estado='disponible')
        datos = {'descuento': '0', 'envio': '0', 'otros_gastos': '0', 'descripcion_otros': '', 'notas': '',
                 'metodo_pago': 'efectivo', 'ruc_cliente': '', 'productos': [str(producto.pk)],
                 'token_envio': str(uuid.uuid4())}
        if sin_datos:
            datos['factura_sin_datos'] = '1'
        else:
            datos['cliente_id'] = str((cliente or self.cliente).pk)
        self.client.force_login(self.dueno)
        self.client.post(reverse('crear_venta'), datos)
        return Venta.objects.filter(empresa=self.empresa).latest('id')

    def factura(self, venta):
        self.client.force_login(self.dueno)
        return self.client.get(reverse('factura_pdf', args=[venta.pk]), {'html': '1'}).content.decode()

    def test_venderle_a_un_cliente_sin_cuenta_la_crea_y_la_factura_trae_la_clave(self):
        venta = self.vender()
        cuenta = self.cuenta()
        self.assertFalse(cuenta.tiene_contrasena)
        self.assertIn(formatear_codigo(cuenta.codigo_activacion), self.factura(venta))

    def test_una_segunda_venta_reusa_la_misma_clave_mientras_esta_vigente(self):
        self.vender()
        primera = self.cuenta().codigo_activacion
        venta = self.vender()
        self.assertEqual(self.cuenta().codigo_activacion, primera)
        self.assertIn(formatear_codigo(primera), self.factura(venta))

    def test_si_la_clave_vencio_sin_usarse_la_proxima_venta_trae_una_nueva(self):
        self.vender()
        vieja = self.cuenta().codigo_activacion
        CuentaCliente.objects.filter(pk=self.cuenta().pk).update(codigo_vence=timezone.now() - timedelta(minutes=1))
        self.vender()
        self.assertNotEqual(self.cuenta().codigo_activacion, vieja)

    def test_con_la_cuenta_activa_las_ventas_no_generan_claves(self):
        self.vender()
        self.primer_acceso(self.cuenta().codigo_activacion)
        venta = self.vender()
        self.assertEqual(self.cuenta().codigo_activacion, '')
        self.assertNotIn('Clave temporal', self.factura(venta))

    def test_una_cuenta_desactivada_no_recibe_clave_al_comprar(self):
        self.vender()
        CuentaCliente.objects.filter(pk=self.cuenta().pk).update(activa=False, codigo_activacion='')
        self.vender()
        self.assertEqual(self.cuenta().codigo_activacion, '')

    def test_el_consumidor_final_y_un_plan_sin_tienda_no_crean_cuentas(self):
        self.vender(sin_datos=True)
        empresa, dueno = crear_empresa_con_dueno('auto-sin', plan=plan_con_modulos('clientes', 'ventas', 'productos'))
        self.empresa, self.dueno = empresa, dueno
        self.cliente.empresas.add(empresa)
        self.vender()
        self.assertEqual(CuentaCliente.objects.count(), 0)

    def test_registrar_al_cliente_en_el_modulo_clientes_crea_su_cuenta(self):
        self.client.post(reverse('crear_cliente'), {'nombre': 'Carla Ruiz', 'ruc_cedula': '1714616123',
                                                    'telefono': '0998887777', 'email': '', 'direccion': ''})
        cuenta = CuentaCliente.objects.get(empresa=self.empresa, cedula='1714616123')
        self.assertTrue(cuenta.codigo_activacion)

    def test_entrar_con_su_contrasena_anula_una_clave_de_recuperacion_pendiente(self):
        self.vender()
        self.primer_acceso(self.cuenta().codigo_activacion)
        self.client.force_login(self.dueno)
        self.dar_acceso()  # el personal emite una clave de recuperación
        temporal = self.cuenta().codigo_activacion
        self.assertTrue(temporal)
        self.assertEqual(self.ingresar(CLAVE).status_code, 302)
        self.assertEqual(self.cuenta().codigo_activacion, '')
        self.assertContains(self.ingresar(temporal), ERROR_INGRESO)

    def test_el_login_es_solo_el_formulario(self):
        respuesta = self.client.get(reverse('tienda_ingresar', args=[self.empresa.slug]))
        self.assertNotContains(respuesta, 'Pídela en caja')
        self.assertNotContains(respuesta, 'olvidaste tu contraseña')
        self.assertNotContains(respuesta, 'Crea tu cuenta')
        self.assertContains(respuesta, 'name="usuario"')
        self.assertContains(respuesta, 'name="password"')


class FichaSinBotonDeAltaManualTests(Base):
    def test_sin_cuenta_la_ficha_no_ofrece_crearla_a_mano(self):
        # La cuenta se crea sola al registrar o vender (T10): no hay botón de alta manual.
        respuesta = self.client.get(reverse('detalle_cliente', args=[self.cliente.pk]))
        self.assertContains(respuesta, 'Sin cuenta en la tienda')
        self.assertNotContains(respuesta, reverse('dar_acceso_tienda', args=[self.cliente.pk]))
        self.assertNotContains(respuesta, 'Crear acceso a la tienda')
