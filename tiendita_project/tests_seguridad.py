"""Cabeceras de seguridad (Sprint 1, T6, S11 y S18).

Content-Security-Policy (django-csp), Referrer-Policy, Permissions-Policy y
X-Frame-Options, comprobadas siempre sobre respuestas HTTP reales.
"""
from django.conf import settings
from django.test import TestCase, override_settings

from empresas.testing import crear_empresa_con_dueno

CSP = 'Content-Security-Policy'
CSP_RO = 'Content-Security-Policy-Report-Only'


def politica(solo_reporte):
    """Los dos ajustes de django-csp tal como los deriva settings.py de CSP_REPORT_ONLY."""
    base = getattr(settings, 'CSP_POLITICA', None)
    return {
        'CONTENT_SECURITY_POLICY': None if solo_reporte else base,
        'CONTENT_SECURITY_POLICY_REPORT_ONLY': base if solo_reporte else None,
    }


def directivas(respuesta, cabecera=CSP_RO):
    """Convierte la cabecera CSP en {directiva: [fuentes]}."""
    resultado = {}
    for parte in respuesta[cabecera].split(';'):
        trozos = parte.split()
        if trozos:
            resultado[trozos[0]] = trozos[1:]
    return resultado


class CabecerasSeguridadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('cabeceras')

    def paginas(self):
        """Una página pública, el login y el panel del admin (sin sesión)."""
        return {
            'login': self.client.get('/login/'),
            'admin': self.client.get(f'/{settings.ADMIN_URL}login/'),
        }

    def pagina_con_sesion(self):
        self.client.force_login(self.dueno)
        return self.client.get('/ventas/')

    # --- Content-Security-Policy -------------------------------------------

    def test_por_defecto_envia_solo_report_only(self):
        # Primer despliegue en producción: no bloquea nada, solo informa.
        self.assertTrue(settings.CSP_REPORT_ONLY)
        respuesta = self.client.get('/login/')
        self.assertIn(CSP_RO, respuesta)
        self.assertNotIn(CSP, respuesta)

    def test_report_only_true_no_envia_la_cabecera_que_bloquea(self):
        with override_settings(**politica(True)):
            respuestas = list(self.paginas().values()) + [self.pagina_con_sesion()]
        for respuesta in respuestas:
            self.assertEqual(respuesta.status_code, 200)
            self.assertIn(CSP_RO, respuesta)
            self.assertNotIn(CSP, respuesta)

    def test_report_only_false_envia_la_cabecera_que_bloquea(self):
        with override_settings(**politica(False)):
            respuestas = list(self.paginas().values()) + [self.pagina_con_sesion()]
        for respuesta in respuestas:
            self.assertEqual(respuesta.status_code, 200)
            self.assertIn(CSP, respuesta)
            self.assertNotIn(CSP_RO, respuesta)

    def test_la_misma_politica_con_cualquier_modo(self):
        with override_settings(**politica(True)):
            en_reporte = self.client.get('/login/')[CSP_RO]
        with override_settings(**politica(False)):
            bloqueando = self.client.get('/login/')[CSP]
        self.assertEqual(en_reporte, bloqueando)

    def test_directivas_de_endurecimiento(self):
        d = directivas(self.client.get('/login/'))
        self.assertEqual(d['frame-ancestors'], ["'none'"])
        self.assertEqual(d['object-src'], ["'none'"])
        self.assertEqual(d['base-uri'], ["'self'"])
        self.assertEqual(d['form-action'], ["'self'"])
        self.assertEqual(d['default-src'], ["'self'"])

    def test_la_politica_permite_lo_que_las_plantillas_cargan(self):
        d = directivas(self.client.get('/login/'))
        for fuente in ('https://cdn.jsdelivr.net', 'https://code.jquery.com', "'self'"):
            self.assertIn(fuente, d['script-src'])
        for fuente in ('https://cdn.jsdelivr.net', 'https://fonts.googleapis.com', "'self'"):
            self.assertIn(fuente, d['style-src'])
        for fuente in ('https://fonts.gstatic.com', 'https://cdn.jsdelivr.net', "'self'"):
            self.assertIn(fuente, d['font-src'])
        for fuente in ('https://res.cloudinary.com', 'data:', 'blob:', "'self'"):
            self.assertIn(fuente, d['img-src'])
        self.assertEqual(d['connect-src'], ["'self'"])

    def test_unsafe_inline_solo_donde_las_plantillas_lo_exigen(self):
        # Hay <script> y <style> en línea y onclick= en decenas de plantillas.
        d = directivas(self.client.get('/login/'))
        self.assertIn("'unsafe-inline'", d['script-src'])
        self.assertIn("'unsafe-inline'", d['style-src'])
        for directiva, fuentes in d.items():
            if directiva not in ('script-src', 'style-src'):
                self.assertNotIn("'unsafe-inline'", fuentes, directiva)
            self.assertNotIn("'unsafe-eval'", fuentes, directiva)

    def test_vistas_sameorigin_conservan_la_vista_previa_en_iframe(self):
        # tienda_publica va en un iframe de configuracion_tienda.html: con
        # frame-ancestors 'none' el navegador la bloquearía aunque X-Frame-Options
        # diga SAMEORIGIN (frame-ancestors manda sobre X-Frame-Options).
        tienda = self.client.get(f'/tienda/{self.empresa.slug}/')
        self.assertEqual(tienda.status_code, 200)
        self.assertEqual(tienda['X-Frame-Options'], 'SAMEORIGIN')
        self.assertEqual(directivas(tienda)['frame-ancestors'], ["'self'"])
        # El resto de la política no cambia.
        resto = {k: v for k, v in directivas(tienda).items() if k != 'frame-ancestors'}
        base = {k: v for k, v in directivas(self.client.get('/login/')).items() if k != 'frame-ancestors'}
        self.assertEqual(resto, base)

    def test_tienda_publica_en_modo_bloqueo_tambien_usa_self(self):
        with override_settings(**politica(False)):
            tienda = self.client.get(f'/tienda/{self.empresa.slug}/')
        self.assertEqual(directivas(tienda, CSP)['frame-ancestors'], ["'self'"])
        self.assertNotIn(CSP_RO, tienda)

    # --- Referrer-Policy, Permissions-Policy, X-Frame-Options ---------------

    def test_referrer_policy(self):
        respuestas = list(self.paginas().values()) + [self.pagina_con_sesion()]
        for respuesta in respuestas:
            self.assertEqual(respuesta['Referrer-Policy'], 'same-origin')

    def test_permissions_policy(self):
        # geolocation=(self): solo el propio sitio puede pedir el GPS (pin del mapa de entrega, P2); terceros no.
        esperado = 'camera=(), microphone=(), geolocation=(self), payment=()'
        respuestas = list(self.paginas().values()) + [self.pagina_con_sesion()]
        respuestas.append(self.client.get(f'/tienda/{self.empresa.slug}/'))
        for respuesta in respuestas:
            self.assertEqual(respuesta['Permissions-Policy'], esperado)

    def test_x_frame_options_deny(self):
        respuestas = list(self.paginas().values()) + [self.pagina_con_sesion()]
        for respuesta in respuestas:
            self.assertEqual(respuesta['X-Frame-Options'], 'DENY')

    def test_panel_admin_y_tienda_publica_llevan_las_cabeceras(self):
        admin = self.client.get(f'/{settings.ADMIN_URL}login/')
        tienda = self.client.get(f'/tienda/{self.empresa.slug}/')
        for respuesta in (admin, tienda):
            self.assertIn(CSP_RO, respuesta)
            self.assertIn('Permissions-Policy', respuesta)
            self.assertIn('Referrer-Policy', respuesta)

    # --- Preservación ---------------------------------------------------------

    def test_home_y_login_siguen_respondiendo(self):
        self.assertEqual(self.client.get('/login/').status_code, 200)
        home = self.client.get('/')
        self.assertEqual(home.status_code, 302)
        self.assertEqual(home['Location'], '/router/')
        self.assertEqual(self.client.get('/router/').status_code, 302)  # sin sesión → login
        self.assertEqual(self.pagina_con_sesion().status_code, 200)
