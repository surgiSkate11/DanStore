from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.models import ConfiguracionSaaS

# campo del modelo -> (etiqueta en inglés que había, etiqueta en español esperada)
ETIQUETAS = {
    'stripe_secret_key': ('Stripe Secret Key', 'Clave secreta de Stripe'),
    'stripe_public_key': ('Stripe Publishable Key', 'Clave pública de Stripe'),
    'paypal_client_id': ('PayPal Client ID', 'ID de cliente de PayPal'),
    'paypal_secret_key': ('PayPal Secret Key', 'Clave secreta de PayPal'),
    'payphone_token': ('PayPhone Bearer Token', 'Token de acceso de PayPhone'),
    'mercadopago_token': ('MercadoPago Access Token', 'Token de acceso de MercadoPago'),
    'coinbase_api_key': ('Coinbase API Key', 'Clave de API de Coinbase'),
    'razorpay_key_id': ('Razorpay Key ID', 'ID de clave de Razorpay'),
    'razorpay_key_secret': ('Razorpay Key Secret', 'Clave secreta de Razorpay'),
}


class EtiquetasConfiguracionSaasEnEspanolTests(TestCase):
    def test_el_modelo_tiene_etiquetas_en_espanol(self):
        for campo, (ingles, espanol) in ETIQUETAS.items():
            etiqueta = str(ConfiguracionSaaS._meta.get_field(campo).verbose_name)
            self.assertEqual(etiqueta, espanol, campo)
            self.assertNotEqual(etiqueta, ingles, campo)

    def test_el_formulario_generico_muestra_las_etiquetas_en_espanol(self):
        admin = User.objects.create_superuser('root_etq', 'root_etq@example.com', 'Clave-prueba-123')
        self.client.force_login(admin)
        config, _ = ConfiguracionSaaS.objects.get_or_create(id=1)
        url = reverse('saas_editar_registro', args=['empresas', 'configuracionsaas', config.id])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        for ingles, espanol in ETIQUETAS.values():
            self.assertIn(espanol, html)
            self.assertNotIn(ingles, html)
