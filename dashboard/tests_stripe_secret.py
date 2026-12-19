import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.models import ConfiguracionSaaS

CLAVE_GUARDADA = 'sk_test_clave_guardada_123'
CLAVE_NUEVA = 'sk_test_clave_nueva_456'


class StripeSecretUnSoloInputTests(TestCase):
    """El formulario de configuración SaaS tenía dos inputs name="stripe_secret".

    El navegador envía ambos y QueryDict.get() devuelve el ÚLTIMO, así que lo que
    el superusuario escribía en el primer input se perdía.
    """

    def setUp(self):
        self.admin = User.objects.create_superuser('root', 'root@example.com', 'Clave-prueba-123')
        self.client.force_login(self.admin)
        config, _ = ConfiguracionSaaS.objects.get_or_create(id=1)
        config.stripe_secret_key = CLAVE_GUARDADA
        config.save()
        self.url = reverse('saas_configuracion')

    def inputs_stripe_secret(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        return html, re.findall(r'<input[^>]*name="stripe_secret"[^>]*>', html)

    def clave_en_base(self):
        return ConfiguracionSaaS.objects.get(id=1).stripe_secret_key

    def enviar_como_navegador(self, escrito_en_cada_input):
        """Un valor por cada input name="stripe_secret" del HTML, igual que un navegador."""
        _, inputs = self.inputs_stripe_secret()
        valores = list(escrito_en_cada_input) + [''] * (len(inputs) - len(escrito_en_cada_input))
        return self.client.post(self.url, {'stripe_secret': valores[:len(inputs)]})

    def test_hay_exactamente_un_input_stripe_secret(self):
        _, inputs = self.inputs_stripe_secret()
        self.assertEqual(len(inputs), 1, inputs)
        self.assertIn('type="password"', inputs[0])

    def test_no_expone_la_clave_guardada_en_el_html(self):
        html, inputs = self.inputs_stripe_secret()
        self.assertNotIn(CLAVE_GUARDADA, html)
        valor = re.search(r'value="([^"]*)"', inputs[0])
        self.assertTrue(valor is None or valor.group(1) == '', inputs[0])

    def test_indica_que_ya_hay_una_clave_guardada(self):
        html, _ = self.inputs_stripe_secret()
        self.assertIn('Ya hay una clave guardada', html)
        self.assertIn('Dejar en blanco para no cambiar', html)

    def test_dejar_vacio_conserva_la_clave_guardada(self):
        resp = self.enviar_como_navegador([''])
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.clave_en_base(), CLAVE_GUARDADA)

    def test_escribir_una_clave_nueva_la_guarda(self):
        # El usuario escribe en el primer (y único) input del formulario.
        resp = self.enviar_como_navegador([CLAVE_NUEVA])
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.clave_en_base(), CLAVE_NUEVA)
