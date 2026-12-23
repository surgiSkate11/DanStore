"""PostgreSQL rechaza el carácter NUL en un parámetro de texto (ValueError → 500); SQLite no."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


class BuscadorGenericoSinNulTests(TestCase):
    def test_buscar_con_nul_responde_200(self):
        superadmin = User.objects.create_superuser('super_nul', 'sn@example.com', 'Clave-prueba-123')
        self.client.force_login(superadmin)
        url = reverse('saas_listar_registros', args=['auth', 'user'])
        for q in ('\x00', 'su\x00per'):
            self.assertEqual(self.client.get(url, {'q': q}).status_code, 200, repr(q))
