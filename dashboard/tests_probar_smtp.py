import smtplib
import socket
import ssl
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.models import ConfiguracionSaaS

MSG_AUTENTICACION = 'El usuario o la contraseña del correo no son correctos.'
MSG_CONEXION = 'No se pudo conectar con el servidor de correo. Revisa el servidor y el puerto.'
MSG_CIFRADO = 'Falló el cifrado TLS/SSL. Revisa el tipo de cifrado y el puerto.'
MSG_REMITENTE = 'El correo del remitente no es válido o el servidor no lo acepta.'
MSG_GENERICO = 'No se pudo enviar el correo de prueba. Revisa la configuración del servidor de correo.'


class ProbarSmtpMensajesEnEspanolTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root_smtp', 'root_smtp@example.com', 'Clave-prueba-123')
        self.client.force_login(self.admin)
        self.url = reverse('saas_configuracion_test_smtp')

    def probar(self, error):
        with mock.patch('dashboard.views.enviar_correo_saas', side_effect=error):
            with self.assertLogs('dashboard.views', level='WARNING') as logs:
                resp = self.client.post(self.url, {'smtp_test_recipient': 'destino@example.com'})
        return resp, logs

    def comprobar(self, error, esperado):
        detalle = str(error)
        resp, logs = self.probar(error)
        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertFalse(data['ok'])
        self.assertEqual(data['message'], esperado)
        # El detalle técnico en inglés no sale en la respuesta ni se guarda...
        self.assertNotIn(detalle, resp.content.decode())
        config = ConfiguracionSaaS.objects.get(id=1)
        self.assertEqual(config.smtp_last_test_status, 'error')
        self.assertEqual(config.smtp_last_test_message, esperado)
        # ...pero queda en el registro.
        self.assertTrue(any(detalle in linea for linea in logs.output), logs.output)

    def test_autenticacion_fallida(self):
        self.comprobar(smtplib.SMTPAuthenticationError(535, b'5.7.8 Username and Password not accepted'), MSG_AUTENTICACION)

    def test_conexion_rechazada(self):
        self.comprobar(ConnectionRefusedError(111, 'Connection refused'), MSG_CONEXION)

    def test_tiempo_agotado(self):
        self.comprobar(socket.timeout('timed out'), MSG_CONEXION)

    def test_servidor_desconectado(self):
        self.comprobar(smtplib.SMTPServerDisconnected('Connection unexpectedly closed'), MSG_CONEXION)

    def test_error_tls_ssl(self):
        self.comprobar(ssl.SSLError(1, '[SSL: WRONG_VERSION_NUMBER] wrong version number'), MSG_CIFRADO)

    def test_starttls_no_soportado(self):
        self.comprobar(smtplib.SMTPNotSupportedError('STARTTLS extension not supported by server.'), MSG_CIFRADO)

    def test_remitente_invalido(self):
        self.comprobar(smtplib.SMTPSenderRefused(553, b'5.1.7 The sender address is invalid', 'x@'), MSG_REMITENTE)

    def test_error_desconocido_usa_mensaje_generico(self):
        self.comprobar(RuntimeError('boom interno raro'), MSG_GENERICO)

    def test_envio_correcto_no_cambia(self):
        with mock.patch('dashboard.views.enviar_correo_saas', return_value=1):
            resp = self.client.post(self.url, {'smtp_test_recipient': 'destino@example.com'})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        self.assertIn('destino@example.com', data['message'])
        self.assertEqual(ConfiguracionSaaS.objects.get(id=1).smtp_last_test_status, 'success')

    def test_aviso_propio_en_espanol_se_conserva(self):
        aviso = 'Se alcanzó el límite diario de 5 correos.'
        resp, _ = self.probar(ValueError(aviso))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['message'], aviso)
