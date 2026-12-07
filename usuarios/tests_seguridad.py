"""Registro de logins fallidos (Sprint 2, T1, S1-S2, S4)."""
import hashlib

from django.contrib.auth.models import User
from django.test import TestCase


class LoginFallidoRegistroTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('dueno_ana', 'ana@example.com', 'ClaveCorrecta#2026')

    def _huella(self, texto):
        return hashlib.sha256(texto.lower().encode()).hexdigest()[:12]

    def _fallar(self, usuario, **extra):
        with self.assertLogs('seguridad', level='WARNING') as registro:
            respuesta = self.client.post('/login/', {'username': usuario, 'password': 'MalaClave!999'}, **extra)
        return respuesta, registro

    def test_login_fallido_registra_warning_con_usuario_enmascarado_e_ip(self):
        respuesta, registro = self._fallar('dueno_ana', REMOTE_ADDR='203.0.113.9')
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(registro.records), 1)
        self.assertEqual(registro.records[0].levelname, 'WARNING')
        mensaje = registro.records[0].getMessage()
        self.assertIn('203.0.113.9', mensaje)
        self.assertIn(self._huella('dueno_ana'), mensaje)
        self.assertNotIn('dueno_ana', mensaje)
        self.assertNotIn('MalaClave!999', mensaje)

    def test_correo_como_usuario_tampoco_aparece_en_claro(self):
        _, registro = self._fallar('ana@example.com')
        mensaje = registro.records[0].getMessage()
        self.assertNotIn('ana@example.com', mensaje)
        self.assertIn(self._huella('ana@example.com'), mensaje)

    def test_usa_la_ip_del_cliente_detras_de_cloudflare(self):
        _, registro = self._fallar('nadie', REMOTE_ADDR='10.21.157.68', HTTP_CF_CONNECTING_IP='99.61.165.29',
                                   HTTP_X_FORWARDED_FOR='1.2.3.4, 104.22.17.40')
        mensaje = registro.records[0].getMessage()
        self.assertIn('99.61.165.29', mensaje)
        self.assertNotIn('1.2.3.4', mensaje)

    def test_usuario_con_saltos_de_linea_no_inyecta_lineas(self):
        _, registro = self._fallar('x\nLINEA FALSA')
        self.assertEqual(len(registro.records), 1)
        self.assertNotIn('\n', registro.records[0].getMessage())

    def test_login_correcto_no_registra_aviso(self):
        with self.assertNoLogs('seguridad', level='WARNING'):
            self.client.post('/login/', {'username': 'dueno_ana', 'password': 'ClaveCorrecta#2026'})

    def test_login_fallido_sigue_mostrando_el_mensaje_de_siempre(self):
        with self.assertLogs('seguridad', level='WARNING'):
            respuesta = self.client.post('/login/', {'username': 'dueno_ana', 'password': 'x'}, follow=True)
        self.assertContains(respuesta, 'Usuario o contraseña incorrectos.')
