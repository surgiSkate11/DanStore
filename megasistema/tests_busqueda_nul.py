"""PostgreSQL rechaza el carácter NUL en un parámetro de texto (ValueError → 500); SQLite no."""
from django.test import TestCase
from django.urls import reverse

from .tests_directorio import abrir_directorio


class BuscadorDelDirectorioSinNulTests(TestCase):
    def test_buscar_con_nul_responde_200(self):
        abrir_directorio()
        for q in ('\x00', 'pa\x00n'):
            self.assertEqual(self.client.get(reverse('explorar_inicio'), {'q': q}).status_code, 200, repr(q))
