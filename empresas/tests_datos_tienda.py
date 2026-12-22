"""Pulido T1 (S1, S5 de odd/tasks/pulido-fase.md): «Datos de la tienda» sin duplicados.

WhatsApp, redes y sitio web viven en `datos_tienda`; el editor visual conserva colores, logo y textos;
el nombre del negocio solo se edita en Perfil; la guía ya no pide cuenta bancaria; el horario cuenta
como hecho solo al guardarlo y el aviso del Inicio cuenta solo lo obligatorio.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.configuracion_inicial import estado_configuracion
from empresas.models import AjustesTienda, CuentaBancaria, Empresa, HorarioAtencion
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

CLAVE = 'Clave-prueba-123'
CAMPOS = ('telefono_whatsapp', 'instagram_url', 'facebook_url', 'tiktok_url', 'x_url', 'youtube_url', 'sitio_web')
DATOS = {
    'telefono_whatsapp': '593991234567',
    'instagram_url': 'https://instagram.com/tienda',
    'facebook_url': 'https://facebook.com/tienda',
    'tiktok_url': 'https://tiktok.com/@tienda',
    'x_url': 'https://x.com/tienda',
    'youtube_url': 'https://youtube.com/@tienda',
    'sitio_web': 'https://tienda.example.com',
}


def _valores(empresa):
    return {c: getattr(Empresa.objects.get(pk=empresa.pk), c) for c in CAMPOS}


def _mensajes(respuesta):
    return [str(m) for m in respuesta.context['messages']]


def _lista_de_pasos(respuesta):
    """El HTML de la lista de pasos de la guía (sin el menú lateral, que también enlaza a la tienda)."""
    html = respuesta.content.decode()
    return html[html.index('<ol class="ds-steps">'):html.index('</ol>')]


def _horarios_post():
    datos = {}
    for dia in range(7):
        datos[f'h{dia}-abierto'] = 'on'
        datos[f'h{dia}-apertura'] = '08:00'
        datos[f'h{dia}-cierre'] = '18:00'
    return datos


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('datos-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('datos-b')
        for usuario in (self.dueno, self.dueno_otra):
            usuario.profile.onboarding_completado = True
            usuario.profile.save(update_fields=['onboarding_completado'])
        self.client.force_login(self.dueno)
        self.url = reverse('datos_tienda')


class PaginaDatosTiendaTests(Base):
    def test_la_url_vive_bajo_configuracion_tienda_datos(self):
        self.assertTrue(self.url.endswith('configuracion-tienda/datos/'))

    def test_muestra_los_siete_campos_con_los_valores_actuales(self):
        Empresa.objects.filter(pk=self.empresa.pk).update(**DATOS)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Datos de la tienda')
        for campo, valor in DATOS.items():
            self.assertContains(r, f'name="{campo}"')
            self.assertContains(r, valor)

    def test_no_pide_el_nombre_ni_colores(self):
        r = self.client.get(self.url)
        for campo in ('nombre_empresa', 'color_primario', 'logo'):
            self.assertNotContains(r, f'name="{campo}"')

    def test_guarda_los_datos_y_avisa_con_un_toast(self):
        r = self.client.post(self.url, DATOS, follow=True)
        self.assertRedirects(r, self.url)
        self.assertEqual(_valores(self.empresa), DATOS)
        self.assertIn('Datos de la tienda guardados.', _mensajes(r))

    def test_admite_dejar_todo_en_blanco_para_quitar_un_dato(self):
        Empresa.objects.filter(pk=self.empresa.pk).update(**DATOS)
        self.client.post(self.url, {c: '' for c in CAMPOS})
        self.assertEqual(_valores(self.empresa), {c: '' for c in CAMPOS})

    def test_el_telefono_acepta_espacios_y_signo_mas_y_se_guarda_solo_con_numeros(self):
        self.client.post(self.url, {**DATOS, 'telefono_whatsapp': '+593 99-123 4567'})
        self.assertEqual(_valores(self.empresa)['telefono_whatsapp'], '593991234567')

    def test_telefono_invalido_no_guarda_nada_y_avisa_en_espanol(self):
        antes = _valores(self.empresa)
        for malo in ('abc', '12345', '5939912345678901234', '593991234567; DROP'):
            with self.subTest(telefono=malo):
                r = self.client.post(self.url, {**DATOS, 'telefono_whatsapp': malo}, follow=True)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(_valores(self.empresa), antes)
                self.assertTrue(any('WhatsApp' in m for m in _mensajes(r)), _mensajes(r))
                self.assertNotIn('Datos de la tienda guardados.', _mensajes(r))

    def test_url_invalida_no_guarda_nada_y_avisa_en_espanol(self):
        antes = _valores(self.empresa)
        for campo in CAMPOS[1:]:
            for mala in ('no es una url', 'javascript:alert(1)'):
                with self.subTest(campo=campo, url=mala):
                    r = self.client.post(self.url, {**DATOS, campo: mala}, follow=True)
                    self.assertEqual(_valores(self.empresa), antes)
                    self.assertTrue(any('enlace' in m.lower() for m in _mensajes(r)), _mensajes(r))

    def test_el_nombre_no_se_cambia_desde_aqui(self):
        nombre = self.empresa.nombre
        self.client.post(self.url, {**DATOS, 'nombre_empresa': 'Nombre Hackeado', 'nombre': 'Otro'})
        self.assertEqual(Empresa.objects.get(pk=self.empresa.pk).nombre, nombre)

    def test_es_por_empresa_el_post_nunca_toca_a_otra(self):
        Empresa.objects.filter(pk=self.otra.pk).update(telefono_whatsapp='593000000000')
        self.client.post(self.url, {**DATOS, 'empresa': self.otra.pk, 'empresa_id': self.otra.pk, 'id': self.otra.pk})
        self.assertEqual(_valores(self.empresa), DATOS)
        self.assertEqual(Empresa.objects.get(pk=self.otra.pk).telefono_whatsapp, '593000000000')

    def test_la_otra_empresa_no_ve_los_datos_de_esta(self):
        Empresa.objects.filter(pk=self.empresa.pk).update(**DATOS)
        self.client.force_login(self.dueno_otra)
        self.assertNotContains(self.client.get(self.url), DATOS['sitio_web'])

    def test_plan_sin_tienda_queda_bloqueado(self):
        empresa, dueno = crear_empresa_con_dueno('datos-sin-tienda', plan=plan_con_modulos('ventas'))
        self.client.force_login(dueno)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, DATOS)
        self.assertEqual(_valores(empresa), {c: '' for c in CAMPOS})

    def test_empleado_sin_permiso_de_editar_la_tienda_no_entra(self):
        mod, _ = ModuloSaaS.objects.get_or_create(codigo='tienda', defaults={'nombre': 'Tienda'})
        cargo = RolEmpresa.objects.create(
            empresa=self.empresa, nombre='Solo ver', permisos_detallados={'tienda': ['ver']})
        cargo.modulos_permitidos.add(mod)
        user = User.objects.create_user(username='emp_datos', password=CLAVE)
        UserProfile.objects.update_or_create(user=user, defaults={
            'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo, 'onboarding_completado': True})
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.post(self.url, DATOS)
        self.assertEqual(_valores(self.empresa), {c: '' for c in CAMPOS})

    def test_sin_sesion_redirige_al_login(self):
        self.client.logout()
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])


class EditorVisualSinDatosTests(Base):
    def test_el_editor_ya_no_trae_whatsapp_redes_sitio_ni_nombre(self):
        r = self.client.get(reverse('configuracion_tienda'))
        for campo in CAMPOS + ('nombre_empresa',):
            self.assertNotContains(r, f'name="{campo}"')
        self.assertNotContains(r, 'Administrar cuentas bancarias')

    def test_el_editor_conserva_colores_logo_textos_promo_y_vista_previa(self):
        r = self.client.get(reverse('configuracion_tienda'))
        for campo in ('color_primario', 'color_fondo', 'color_cabecera', 'color_texto', 'logo',
                      'landing_titulo', 'landing_descripcion', 'mensaje_promocional'):
            self.assertContains(r, f'name="{campo}"')
        self.assertContains(r, 'id="previewFrame"')

    def test_el_editor_enlaza_a_datos_de_la_tienda(self):
        self.assertContains(self.client.get(reverse('configuracion_tienda')), f'href="{self.url}"')

    def test_enviar_esos_campos_al_editor_no_cambia_nada(self):
        antes = _valores(self.empresa)
        nombre = self.empresa.nombre
        r = self.client.post(reverse('configuracion_tienda'), {
            **DATOS, 'nombre_empresa': 'Nombre Nuevo', 'color_primario': '#9F1239'}, follow=True)
        self.assertEqual(_valores(self.empresa), antes)
        self.assertEqual(Empresa.objects.get(pk=self.empresa.pk).nombre, nombre)
        self.assertEqual(Empresa.objects.get(pk=self.empresa.pk).color_primario, '#9F1239')
        self.assertIn('Configuración de la tienda actualizada con éxito.', _mensajes(r))

    def test_guardar_el_editor_no_borra_los_datos_ya_guardados(self):
        Empresa.objects.filter(pk=self.empresa.pk).update(**DATOS)
        self.client.post(reverse('configuracion_tienda'), {
            'color_primario': '#9F1239', 'landing_titulo': 'Hola', 'mensaje_promocional': 'Promo'})
        self.assertEqual(_valores(self.empresa), DATOS)
        self.assertEqual(Empresa.objects.get(pk=self.empresa.pk).landing_titulo, 'Hola')

    def test_el_nombre_solo_se_edita_en_perfil(self):
        r = self.client.get(reverse('perfil'))
        self.assertContains(r, 'name="nombre_empresa"')
        self.assertContains(r, 'value="Datos-A"')


class GuiaSinCuentaBancariaTests(Base):
    def pasos(self, empresa=None):
        return {p['codigo']: p for p in estado_configuracion(empresa or self.empresa)['pasos']}

    def test_los_pasos_son_tienda_horario_y_primer_producto(self):
        self.assertEqual([p['codigo'] for p in estado_configuracion(self.empresa)['pasos']],
                         ['tienda', 'horario', 'primer_producto'])

    def test_revisar_datos_de_tu_tienda_abre_datos_tienda(self):
        self.assertEqual(self.pasos()['tienda']['url'], self.url)
        self.empresa.telefono_whatsapp = '593991234567'
        self.empresa.save(update_fields=['telefono_whatsapp'])
        r = self.client.get(reverse('configuracion_inicial'))
        self.assertContains(r, 'Revisar')
        guia = _lista_de_pasos(r)
        self.assertIn(f'href="{self.url}"', guia)
        self.assertNotIn(f'href="{reverse("configuracion_tienda")}"', guia)

    def test_la_guia_ya_no_menciona_la_cuenta_bancaria(self):
        r = self.client.get(reverse('configuracion_inicial'))
        self.assertNotContains(r, 'Cuenta bancaria')
        self.assertNotIn(f'href="{reverse("cuentas_bancarias")}"', _lista_de_pasos(r))

    def test_solo_la_tienda_es_obligatoria(self):
        estado = estado_configuracion(self.empresa)
        self.assertEqual([p['obligatorio'] for p in estado['pasos']], [True, False, False])
        self.assertEqual(estado['faltan_obligatorios'], 1)

    def test_tener_cuenta_bancaria_ya_no_cambia_la_guia(self):
        antes = estado_configuracion(self.empresa)
        CuentaBancaria.objects.create(empresa=self.empresa, banco='Banco', numero='2200123456', titular='T')
        self.assertEqual(estado_configuracion(self.empresa), antes)


class HorarioSoloAlGuardarTests(Base):
    def paso(self, empresa=None):
        return {p['codigo']: p for p in estado_configuracion(empresa or self.empresa)['pasos']}['horario']

    def test_abrir_la_pantalla_no_completa_el_paso(self):
        self.assertEqual(self.client.get(reverse('horarios_tienda')).status_code, 200)
        self.assertTrue(HorarioAtencion.objects.filter(empresa=self.empresa).exists())
        self.assertFalse(self.paso()['completo'])
        self.assertIsNone(AjustesTienda.de(self.empresa).horario_confirmado_en)

    def test_solo_crear_las_filas_no_completa_el_paso(self):
        HorarioAtencion.semana(self.empresa)
        self.assertFalse(self.paso()['completo'])

    def test_guardar_horarios_completa_el_paso(self):
        r = self.client.post(reverse('horarios_tienda'), _horarios_post(), follow=True)
        self.assertIn('Horarios de atención guardados.', _mensajes(r))
        self.assertTrue(self.paso()['completo'])
        self.assertIsNotNone(AjustesTienda.de(self.empresa).horario_confirmado_en)

    def test_un_envio_invalido_no_completa_el_paso(self):
        datos = _horarios_post()
        datos['h0-cierre'] = '07:00'
        self.client.post(reverse('horarios_tienda'), datos)
        self.assertFalse(self.paso()['completo'])

    def test_guardar_en_una_empresa_no_completa_la_otra(self):
        self.client.post(reverse('horarios_tienda'), _horarios_post())
        self.assertFalse(self.paso(self.otra)['completo'])


class AvisoDelInicioSoloObligatoriosTests(Base):
    AVISO = 'Configura tu tienda'

    def test_cuenta_solo_los_pasos_obligatorios_pendientes(self):
        r = self.client.get(reverse('dashboard_tenant'))
        self.assertContains(r, f'{self.AVISO} (falta 1 paso obligatorio)')
        self.assertNotContains(r, '0 de 3')

    def test_los_pasos_opcionales_no_cambian_el_conteo(self):
        self.client.post(reverse('horarios_tienda'), _horarios_post())
        self.assertContains(self.client.get(reverse('dashboard_tenant')), f'{self.AVISO} (falta 1 paso obligatorio)')

    def test_desaparece_al_completar_lo_obligatorio_aunque_falten_opcionales(self):
        self.empresa.telefono_whatsapp = '593991234567'
        self.empresa.save(update_fields=['telefono_whatsapp'])
        r = self.client.get(reverse('dashboard_tenant'))
        self.assertNotContains(r, self.AVISO)
        self.assertNotContains(r, f'href="{reverse("configuracion_inicial")}"')

    def test_guardar_los_datos_hace_desaparecer_el_aviso(self):
        self.assertContains(self.client.get(reverse('dashboard_tenant')), self.AVISO)
        self.client.post(self.url, DATOS)
        self.assertNotContains(self.client.get(reverse('dashboard_tenant')), self.AVISO)


class AvisoDeTransferenciaEnEntregaTests(Base):
    AVISO = 'no tienes cuentas bancarias activas'

    def cuenta(self, empresa, **cambios):
        datos = dict(banco='Banco Pichincha', tipo='ahorros', numero='2200123456', titular='Titular', activa=True)
        datos.update(cambios)
        return CuentaBancaria.objects.create(empresa=empresa, **datos)

    def test_sin_cuentas_activas_avisa_y_enlaza_a_cuentas(self):
        r = self.client.get(reverse('entrega_tienda'))
        self.assertContains(r, self.AVISO)
        self.assertContains(r, f'href="{reverse("cuentas_bancarias")}"')

    def test_una_cuenta_inactiva_no_quita_el_aviso(self):
        self.cuenta(self.empresa, activa=False)
        self.assertContains(self.client.get(reverse('entrega_tienda')), self.AVISO)

    def test_la_cuenta_de_otra_empresa_no_quita_el_aviso(self):
        self.cuenta(self.otra)
        self.assertContains(self.client.get(reverse('entrega_tienda')), self.AVISO)

    def test_con_una_cuenta_activa_no_avisa(self):
        self.cuenta(self.empresa)
        self.assertNotContains(self.client.get(reverse('entrega_tienda')), self.AVISO)


class MenuDatosDeLaTiendaTests(Base):
    def test_el_grupo_tienda_enlaza_a_datos_y_lo_marca_como_actual(self):
        html = self.client.get(self.url).content.decode()
        self.assertRegex(html, r'href="%s"[^>]*aria-current="page"' % self.url)
        self.assertIn('Datos de la tienda', html)
        self.assertIn('Colores, logo y textos', html)

    def test_la_pagina_abre_el_grupo_tienda(self):
        html = self.client.get(self.url).content.decode()
        self.assertRegex(html, r'<div class="ds-grupo__cuerpo" data-abierto="true">\s*<ul class="ds-lista" id="grupo-tienda">')

    def test_sin_modulo_tienda_el_enlace_no_aparece(self):
        _, dueno = crear_empresa_con_dueno('menu-datos-sin', plan=plan_con_modulos('ventas'))
        self.client.force_login(dueno)
        self.assertNotIn(f'href="{self.url}"', self.client.get(reverse('dashboard_tenant')).content.decode())
