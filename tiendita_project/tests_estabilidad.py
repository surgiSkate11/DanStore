"""Lote 0 (odd/tasks/lote0-estabilidad.md): conexión a Neon, cierre de sesión, toasts y timeouts."""
import pathlib
import re

import stripe
from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from empresas import pagos
from empresas.testing import crear_empresa_con_dueno

BASE = pathlib.Path(settings.BASE_DIR)


class ConexionNeonTests(TestCase):
    def test_la_conexion_se_comprueba_antes_de_reutilizarla(self):  # S1
        if getattr(settings, 'DATABASE_URL', None):
            self.assertTrue(settings.DATABASES['default'].get('CONN_HEALTH_CHECKS'))
        texto = (BASE / 'tiendita_project' / 'settings.py').read_text(encoding='utf-8')
        self.assertIn('conn_health_checks=True', texto)


class CerrarSesionTests(TestCase):  # S2
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('cierre')
        self.dueno.profile.onboarding_completado = True
        self.dueno.profile.save(update_fields=['onboarding_completado'])
        self.client.force_login(self.dueno)

    def test_el_menu_cierra_sesion_con_un_formulario_post(self):
        html = self.client.get(reverse('dashboard_tenant')).content.decode()
        url = reverse('logout')
        self.assertRegex(html, rf'<form method="post" action="{re.escape(url)}"')
        self.assertNotIn(f'href="{url}"', html)

    def test_post_cierra_la_sesion_y_lleva_al_login(self):
        respuesta = self.client.post(reverse('logout'))
        self.assertRedirects(respuesta, reverse('login'), fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)


class ToastsSinHtmlTests(TestCase):  # S3
    def test_los_toasts_insertan_el_mensaje_como_texto(self):
        base = (BASE / 'templates' / 'base.html').read_text(encoding='utf-8')
        self.assertNotIn('<p>${message}</p>', base)
        self.assertEqual(base.count("toast.querySelector('p').textContent = message;"), 2)

    def test_los_mensajes_del_servidor_pasan_por_escapejs_y_texto_plano(self):
        # escapejs protege la cadena JS; textContent evita que el HTML se ejecute al mostrarlo.
        base = (BASE / 'templates' / 'base.html').read_text(encoding='utf-8')
        self.assertIn("showDjangoToast('{{ message|escapejs }}'", base)
        self.assertIn("toast.querySelector('p').textContent = message;", base)

    def test_los_nombres_del_modal_de_confirmacion_se_escapan(self):
        for ruta, variable in [('clientes/top_clientes.html', 'nombre'),
                               ('dashboard/saas_empresas.html', 'empresaNombre'),
                               ('dashboard/saas_equipo.html', 'username'),
                               ('empresas/roles.html', 'nombre'),
                               ('empresas/empleados.html', 'username')]:
            with self.subTest(ruta=ruta):
                texto = (BASE / 'templates' / ruta).read_text(encoding='utf-8')
                self.assertNotIn('<strong>${%s}</strong>' % variable, texto)
                self.assertIn('escaparHtml(%s)' % variable, texto)


class TimeoutsExternosTests(TestCase):  # S4, S5
    def test_gunicorn_tiene_varios_procesos_y_timeout(self):
        procfile = (BASE / 'Procfile').read_text(encoding='utf-8')
        self.assertIn('--workers 2', procfile)
        self.assertIn('--timeout 60', procfile)

    def test_stripe_tiene_timeout(self):
        self.assertEqual(stripe.default_http_client._timeout, pagos.TIMEOUT_SEGUNDOS)

    def test_las_pasarelas_con_requests_tienen_timeout(self):
        vista = (BASE / 'empresas' / 'views.py').read_text(encoding='utf-8')
        llamadas = re.findall(r'requests\.(?:get|post)\([^\n]*\)', vista)
        self.assertTrue(llamadas)
        for llamada in llamadas:
            with self.subTest(llamada=llamada[:60]):
                self.assertIn('timeout=', llamada)
