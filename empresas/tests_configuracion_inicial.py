"""Asistente de configuración (Sprint 2, 4.5): pasos, aviso en el Dashboard y aislamiento por empresa.

Cubre S1-S6 de odd/tasks/sprint-2-asistente-config.md.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.configuracion_inicial import estado_configuracion
from empresas.models import CuentaBancaria, HorarioAtencion
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

CLAVE = 'Clave-prueba-123'
AVISO = 'Configura tu tienda'


def _cuenta(empresa, **cambios):
    datos = dict(banco='Banco Pichincha', tipo='ahorros', numero='2200123456',
                 titular='Panadería Don Luis', activa=True)
    datos.update(cambios)
    return CuentaBancaria.objects.create(empresa=empresa, **datos)


def _producto(empresa, nombre='Pan'):
    tipo, _ = TipoProducto.objects.get_or_create(empresa=empresa, nombre='General')
    return Producto.objects.create(
        empresa=empresa, nombre=nombre, tipo_producto=tipo,
        precio=Decimal('1'), stock=5, estado='disponible',
    )


def _configurar_tienda(empresa, telefono='593991234567'):
    empresa.telefono_whatsapp = telefono
    empresa.save(update_fields=['telefono_whatsapp'])


class AsistenteBase(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('tienda-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('tienda-b')
        for usuario in (self.dueno, self.dueno_otra):
            usuario.profile.onboarding_completado = True
            usuario.profile.save(update_fields=['onboarding_completado'])
        self.client.force_login(self.dueno)
        self.url = reverse('configuracion_inicial')
        self.dashboard = reverse('dashboard_tenant')

    def pasos(self, empresa=None):
        estado = estado_configuracion(empresa or self.empresa)
        return {p['codigo']: p for p in estado['pasos']}

    def empleado(self):
        mod, _ = ModuloSaaS.objects.get_or_create(codigo='tienda', defaults={'nombre': 'Tienda'})
        cargo = RolEmpresa.objects.create(
            empresa=self.empresa, nombre='Cargo tienda', permisos_detallados={'tienda': ['ver', 'editar']})
        cargo.modulos_permitidos.add(mod)
        user = User.objects.create_user(username='emp_tienda', password=CLAVE)
        UserProfile.objects.update_or_create(user=user, defaults={
            'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo, 'onboarding_completado': True})
        return user


class EstadoDeLosPasosTests(AsistenteBase):
    def test_empresa_nueva_tiene_4_pasos_en_orden_y_ninguno_completo(self):
        estado = estado_configuracion(self.empresa)
        self.assertEqual([p['codigo'] for p in estado['pasos']],
                         ['tienda', 'cuenta_bancaria', 'horario', 'primer_producto'])
        self.assertEqual([p['obligatorio'] for p in estado['pasos']], [True, True, False, False])
        self.assertEqual([p['completo'] for p in estado['pasos']], [False] * 4)
        self.assertEqual((estado['completos'], estado['total'], estado['faltan_obligatorios']), (0, 4, 2))
        self.assertFalse(estado['obligatorios_completos'])

    def test_cada_paso_trae_titulo_descripcion_y_url_de_su_pantalla(self):
        pasos = self.pasos()
        self.assertEqual(pasos['tienda']['url'], reverse('configuracion_tienda'))
        self.assertEqual(pasos['cuenta_bancaria']['url'], reverse('cuentas_bancarias'))
        self.assertEqual(pasos['horario']['url'], reverse('horarios_tienda'))
        self.assertEqual(pasos['primer_producto']['url'], reverse('crear_producto'))
        for paso in pasos.values():
            self.assertTrue(paso['titulo'])
            self.assertTrue(paso['descripcion'])

    def test_tienda_se_completa_con_el_telefono(self):
        _configurar_tienda(self.empresa)
        self.assertTrue(self.pasos()['tienda']['completo'])

    def test_tienda_con_telefono_en_blanco_sigue_incompleta(self):
        _configurar_tienda(self.empresa, telefono='   ')
        self.assertFalse(self.pasos()['tienda']['completo'])

    def test_cuenta_bancaria_activa_completa_el_paso(self):
        _cuenta(self.empresa)
        self.assertTrue(self.pasos()['cuenta_bancaria']['completo'])

    def test_cuenta_inactiva_no_completa_el_paso(self):
        _cuenta(self.empresa, activa=False)
        self.assertFalse(self.pasos()['cuenta_bancaria']['completo'])

    def test_horario_y_producto_completan_sus_pasos(self):
        HorarioAtencion.semana(self.empresa)
        _producto(self.empresa)
        pasos = self.pasos()
        self.assertTrue(pasos['horario']['completo'])
        self.assertTrue(pasos['primer_producto']['completo'])

    def test_los_pasos_opcionales_no_bloquean(self):
        _configurar_tienda(self.empresa)
        _cuenta(self.empresa)
        estado = estado_configuracion(self.empresa)
        self.assertTrue(estado['obligatorios_completos'])
        self.assertEqual((estado['completos'], estado['faltan_obligatorios']), (2, 0))

    def test_calcular_el_estado_no_escribe_nada(self):
        estado_configuracion(self.empresa)
        self.assertFalse(HorarioAtencion.objects.filter(empresa=self.empresa).exists())


class AvisoEnElDashboardTests(AsistenteBase):
    def test_empresa_nueva_el_dueno_ve_el_aviso_con_enlace_al_asistente(self):
        resp = self.client.get(self.dashboard)
        self.assertContains(resp, f'{AVISO} (0 de 4)')
        self.assertContains(resp, f'href="{self.url}"')

    def test_el_aviso_cuenta_los_pasos_completos(self):
        _configurar_tienda(self.empresa)
        resp = self.client.get(self.dashboard)
        self.assertContains(resp, f'{AVISO} (1 de 4)')

    def test_con_los_obligatorios_completos_el_aviso_desaparece(self):
        _configurar_tienda(self.empresa)
        _cuenta(self.empresa)
        resp = self.client.get(self.dashboard)
        self.assertNotContains(resp, AVISO)
        self.assertNotContains(resp, f'href="{self.url}"')

    def test_si_falta_solo_la_cuenta_el_aviso_sigue(self):
        _configurar_tienda(self.empresa)
        self.assertContains(self.client.get(self.dashboard), f'{AVISO} (1 de 4)')

    def test_el_empleado_no_ve_el_aviso(self):
        self.client.force_login(self.empleado())
        resp = self.client.get(self.dashboard)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, AVISO)
        self.assertNotContains(resp, f'href="{self.url}"')


class VistaDelAsistenteTests(AsistenteBase):
    def test_el_dueno_ve_la_barra_de_progreso_y_los_4_pasos(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'empresas/configuracion_inicial.html')
        self.assertContains(resp, 'role="progressbar"')
        self.assertContains(resp, 'aria-valuenow="0"')
        self.assertContains(resp, '0 de 4')
        for titulo in ('Datos de tu tienda', 'Cuenta bancaria', 'Horario de atención', 'Primer producto'):
            self.assertContains(resp, titulo)
        for paso in self.pasos().values():
            self.assertContains(resp, f'href="{paso["url"]}"')
        self.assertNotContains(resp, 'Tu tienda está lista')

    def test_marca_obligatorios_y_opcionales(self):
        resp = self.client.get(self.url)
        # Se cuenta la etiqueta del paso: la plantilla base también usa la palabra "Opcional" en el soporte.
        self.assertContains(resp, 'ds-step-pending">Obligatorio<', count=2)
        self.assertContains(resp, 'ds-step-optional">Opcional<', count=2)

    def test_el_progreso_sigue_a_los_datos_reales(self):
        _configurar_tienda(self.empresa)
        resp = self.client.get(self.url)
        self.assertContains(resp, 'aria-valuenow="25"')
        self.assertContains(resp, '1 de 4')
        self.assertNotContains(resp, 'Tu tienda está lista')

    def test_con_los_obligatorios_completos_muestra_exito_y_enlace_al_dashboard(self):
        _configurar_tienda(self.empresa)
        _cuenta(self.empresa)
        resp = self.client.get(self.url)
        self.assertContains(resp, 'Tu tienda está lista')
        self.assertContains(resp, f'href="{self.dashboard}"')

    def test_los_pasos_opcionales_pendientes_no_impiden_el_exito(self):
        _configurar_tienda(self.empresa)
        _cuenta(self.empresa)
        resp = self.client.get(self.url)
        self.assertFalse(resp.context['configuracion']['pasos'][2]['completo'])
        self.assertContains(resp, 'Tu tienda está lista')

    def test_el_empleado_no_puede_abrir_el_asistente(self):
        self.client.force_login(self.empleado())
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_sin_sesion_redirige_al_login(self):
        self.client.logout()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('login', resp['Location'])

    def test_el_superadmin_va_a_su_panel(self):
        admin = User.objects.create_superuser('root', 'root@example.com', CLAVE)
        self.client.force_login(admin)
        resp = self.client.get(self.url)
        self.assertRedirects(resp, reverse('dashboard_saas'), fetch_redirect_response=False)

    def test_no_acepta_escrituras(self):
        self.assertEqual(self.client.post(self.url, {'telefono_whatsapp': '1'}).status_code, 405)
        self.empresa.refresh_from_db()
        self.assertEqual(self.empresa.telefono_whatsapp, '')


class AislamientoDelAsistenteTests(AsistenteBase):
    def preparar_otra_completa(self):
        _configurar_tienda(self.otra)
        _cuenta(self.otra, banco='Banco Ajeno')
        HorarioAtencion.semana(self.otra)
        _producto(self.otra, nombre='Producto Ajeno')

    def test_los_datos_de_otra_empresa_no_completan_ningun_paso(self):
        self.preparar_otra_completa()
        estado = estado_configuracion(self.empresa)
        self.assertEqual([p['completo'] for p in estado['pasos']], [False] * 4)
        self.assertEqual(estado['completos'], 0)
        self.assertFalse(estado['obligatorios_completos'])

    def test_la_otra_empresa_si_ve_sus_pasos_completos(self):
        self.preparar_otra_completa()
        estado = estado_configuracion(self.otra)
        self.assertEqual(estado['completos'], 4)
        self.assertTrue(estado['obligatorios_completos'])

    def test_el_aviso_y_el_asistente_de_a_ignoran_los_datos_de_b(self):
        self.preparar_otra_completa()
        self.assertContains(self.client.get(self.dashboard), f'{AVISO} (0 de 4)')
        resp = self.client.get(self.url)
        self.assertEqual(resp.context['configuracion']['completos'], 0)
        self.assertNotContains(resp, 'Tu tienda está lista')
        self.assertNotContains(resp, 'Banco Ajeno')
        self.assertNotContains(resp, 'Producto Ajeno')

    def test_la_otra_empresa_no_ve_el_aviso_y_ve_el_exito(self):
        self.preparar_otra_completa()
        self.client.force_login(self.dueno_otra)
        self.assertNotContains(self.client.get(self.dashboard), AVISO)
        self.assertContains(self.client.get(self.url), 'Tu tienda está lista')

    def test_cada_dueno_ve_el_avance_de_su_propia_empresa(self):
        _configurar_tienda(self.empresa)
        _producto(self.otra)
        self.assertEqual(self.client.get(self.url).context['configuracion']['completos'], 1)
        self.client.force_login(self.dueno_otra)
        resp = self.client.get(self.url)
        self.assertEqual(resp.context['configuracion']['completos'], 1)
        self.assertFalse(resp.context['configuracion']['pasos'][0]['completo'])
        self.assertTrue(resp.context['configuracion']['pasos'][3]['completo'])


class GuiaSoloConModulosDelPlanTests(TestCase):
    """Tienda T1 (S2): la guía no enlaza a módulos que el plan no incluye."""

    def test_sin_tienda_no_hay_pasos_de_la_tienda(self):
        from empresas.configuracion_inicial import estado_configuracion
        from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
        empresa, _ = crear_empresa_con_dueno('guia-sin-tienda', plan=plan_con_modulos('productos'))
        estado = estado_configuracion(empresa)
        self.assertEqual([p['codigo'] for p in estado['pasos']], ['primer_producto'])
        self.assertEqual(estado['total'], 1)
        self.assertTrue(estado['obligatorios_completos'])

    def test_sin_productos_no_hay_paso_de_producto(self):
        from empresas.configuracion_inicial import estado_configuracion
        from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
        empresa, _ = crear_empresa_con_dueno('guia-sin-prod', plan=plan_con_modulos('tienda'))
        self.assertEqual([p['codigo'] for p in estado_configuracion(empresa)['pasos']],
                         ['tienda', 'cuenta_bancaria', 'horario'])
