import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.models import ConfiguracionSaaS

CLAVE_PUBLICA = 'pk_test_publica_789'


class ConfiguracionSaasStripePublicaYTextosTests(TestCase):
    """La clave pública de Stripe se guardaba vacía: el input se llamaba
    stripe_public y la vista lee stripe_public_key."""

    def setUp(self):
        self.admin = User.objects.create_superuser('root_cfg', 'root@example.com', 'Clave-prueba-123')
        self.client.force_login(self.admin)
        ConfiguracionSaaS.objects.get_or_create(id=1)
        self.url = reverse('saas_configuracion')

    def html(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def nombre_del_input_publico(self):
        nombres = re.findall(r'<input[^>]*name="(stripe_public[^"]*)"', self.html())
        self.assertEqual(len(nombres), 1, nombres)
        return nombres[0]

    def test_el_input_usa_el_nombre_que_lee_la_vista(self):
        self.assertEqual(self.nombre_del_input_publico(), 'stripe_public_key')

    def test_escribir_la_clave_publica_la_guarda(self):
        # Se envía con el nombre que tiene el input del HTML, igual que un navegador.
        resp = self.client.post(self.url, {self.nombre_del_input_publico(): CLAVE_PUBLICA})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(ConfiguracionSaaS.objects.get(id=1).stripe_public_key, CLAVE_PUBLICA)

    def test_la_clave_publica_guardada_se_muestra_y_se_conserva(self):
        config = ConfiguracionSaaS.objects.get(id=1)
        config.stripe_public_key = CLAVE_PUBLICA
        config.save()
        self.assertIn(f'value="{CLAVE_PUBLICA}"', self.html())

    def test_etiquetas_en_espanol(self):
        html = self.html()
        for nuevo in ('los errores temporales se reintentan', 'ID de cliente (Client ID)', 'Clave secreta (Secret Key)',
                      'Token de acceso (Access Token)', 'ID de la clave (Key ID)',
                      'Clave de API (API Key)', 'Clave secreta (Key Secret)'):
            self.assertIn(nuevo, html)
        self.assertNotIn('helper SMTP', html)
        self.assertNotIn('(Settings)', html)
        for viejo in ('>Client ID<', '>Secret Key<', '>Access Token<', '>Key ID<', '>API Key<', '>Key Secret<'):
            self.assertNotIn(viejo, html)
