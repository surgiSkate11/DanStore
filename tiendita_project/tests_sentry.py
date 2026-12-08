"""Sentry y filtro de datos sensibles (Sprint 2, T1, S1-S5).

No hay red: `sentry_sdk.init` se sustituye por un doble y se revisan sus argumentos.
"""
import logging
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from tiendita_project import sentry as sentry_mod
from tiendita_project.sentry import FILTRADO, configurar_sentry, limpiar_evento


class SinDsnTests(SimpleTestCase):
    """S5: sin SENTRY_DSN no se inicializa Sentry."""

    def test_sin_dsn_no_se_inicializa(self):
        for dsn in ('', None, '   '):
            with self.subTest(dsn=dsn), mock.patch('sentry_sdk.init') as init:
                self.assertFalse(configurar_sentry(dsn))
                init.assert_not_called()

    def test_los_ajustes_traen_los_valores_por_defecto(self):
        self.assertEqual(settings.SENTRY_DSN, '')
        self.assertEqual(settings.SENTRY_TRACES_SAMPLE_RATE, 0.0)
        self.assertEqual(settings.SENTRY_ENVIRONMENT, 'production')


class ConfiguracionTests(SimpleTestCase):
    """S1, S3, S4: con DSN se inicializa sin PII y con el filtro."""

    def setUp(self):
        self.addCleanup(sentry_mod._quitar_handler_seguridad)

    def _configurar(self, **extra):
        with mock.patch('sentry_sdk.init') as init:
            resultado = configurar_sentry('https://clave@o0.ingest.sentry.io/1', **extra)
        return resultado, init

    def test_con_dsn_inicializa_con_opciones_seguras(self):
        resultado, init = self._configurar(environment='staging', traces_sample_rate=0.25)
        self.assertTrue(resultado)
        init.assert_called_once()
        opciones = init.call_args.kwargs
        self.assertEqual(opciones['dsn'], 'https://clave@o0.ingest.sentry.io/1')
        self.assertIs(opciones['send_default_pii'], False)
        self.assertEqual(opciones['environment'], 'staging')
        self.assertEqual(opciones['traces_sample_rate'], 0.25)
        self.assertIs(opciones['before_send'], limpiar_evento)
        nombres = {type(i).__name__ for i in opciones['integrations']}
        self.assertEqual(nombres, {'DjangoIntegration', 'LoggingIntegration'})

    def test_por_defecto_no_hay_trazas(self):
        _, init = self._configurar()
        self.assertEqual(init.call_args.kwargs['traces_sample_rate'], 0.0)

    def test_los_errores_globales_van_a_sentry_a_nivel_error(self):
        _, init = self._configurar()
        logging_int = next(i for i in init.call_args.kwargs['integrations']
                           if type(i).__name__ == 'LoggingIntegration')
        # No se manda cada WARNING del proyecto (django.request avisa cada 404).
        self.assertEqual(logging_int._event_handler.level, logging.ERROR)

    def test_el_logger_seguridad_envia_warning_a_sentry(self):
        self._configurar()
        handlers = [h for h in logging.getLogger('seguridad').handlers
                    if type(h).__name__ == 'EventHandler']
        self.assertEqual(len(handlers), 1)
        self.assertEqual(handlers[0].level, logging.WARNING)

    def test_configurar_dos_veces_no_duplica_el_handler(self):
        self._configurar()
        self._configurar()
        handlers = [h for h in logging.getLogger('seguridad').handlers
                    if type(h).__name__ == 'EventHandler']
        self.assertEqual(len(handlers), 1)

    def test_sin_dsn_el_logger_seguridad_no_tiene_handler_de_sentry(self):
        configurar_sentry('')
        self.assertFalse([h for h in logging.getLogger('seguridad').handlers
                          if type(h).__name__ == 'EventHandler'])


class LimpiarEventoTests(SimpleTestCase):
    """S4: nada sensible sale hacia Sentry."""

    def _evento(self):
        return {
            'request': {
                'url': 'https://danstore.example.com/login/',
                'method': 'POST',
                'query_string': 'next=/ventas/&token=abc123&page=2',
                'data': {'username': 'dueno', 'password': 'Secreta123',
                         'csrfmiddlewaretoken': 'xyz', 'cedula': '0912345678',
                         'ruc': '0912345678001', 'telefono': '0999999999',
                         'email': 'a@b.com', 'cantidad': 3},
                'headers': {'Authorization': 'Bearer t0k3n', 'Cookie': 'sessionid=1',
                            'X-CSRFToken': 'c', 'User-Agent': 'Mozilla'},
                'cookies': {'sessionid': 'abc', 'csrftoken': 'def'},
            },
            'extra': {'client_secret': 's', 'api_token': 't', 'pedido': 15},
            'user': {'email': 'a@b.com', 'ip_address': '1.2.3.4'},
            'breadcrumbs': {'values': [
                {'category': 'query', 'message': 'SELECT 1',
                 'data': {'password': 'x', 'Authorization': 'y', 'tabla': 'ventas'}},
            ]},
            'exception': {'values': [{'stacktrace': {'frames': [
                {'vars': {'password': 'p', 'telefono_cliente': '099', 'total': '5.00'}},
            ]}}]},
        }

    def test_borra_claves_sensibles_en_peticion(self):
        evento = limpiar_evento(self._evento(), {})
        datos = evento['request']['data']
        for clave in ('password', 'csrfmiddlewaretoken', 'cedula', 'ruc', 'telefono', 'email'):
            self.assertEqual(datos[clave], FILTRADO, clave)
        self.assertEqual(datos['username'], 'dueno')
        self.assertEqual(datos['cantidad'], 3)

    def test_borra_cabeceras_y_cookies(self):
        evento = limpiar_evento(self._evento(), {})
        cab = evento['request']['headers']
        for clave in ('Authorization', 'Cookie', 'X-CSRFToken'):
            self.assertEqual(cab[clave], FILTRADO, clave)
        self.assertEqual(cab['User-Agent'], 'Mozilla')
        self.assertEqual(evento['request']['cookies'], FILTRADO)

    def test_limpia_el_query_string(self):
        evento = limpiar_evento(self._evento(), {})
        qs = evento['request']['query_string']
        self.assertNotIn('abc123', qs)
        self.assertIn('page=2', qs)
        self.assertIn('next=', qs)

    def test_limpia_extra_usuario_breadcrumbs_y_variables_de_pila(self):
        evento = limpiar_evento(self._evento(), {})
        self.assertEqual(evento['extra'], {'client_secret': FILTRADO, 'api_token': FILTRADO, 'pedido': 15})
        self.assertEqual(evento['user']['email'], FILTRADO)
        self.assertEqual(evento['user']['ip_address'], '1.2.3.4')
        datos = evento['breadcrumbs']['values'][0]['data']
        self.assertEqual(datos, {'password': FILTRADO, 'Authorization': FILTRADO, 'tabla': 'ventas'})
        variables = evento['exception']['values'][0]['stacktrace']['frames'][0]['vars']
        self.assertEqual(variables, {'password': FILTRADO, 'telefono_cliente': FILTRADO, 'total': '5.00'})

    def test_no_confunde_palabras_que_contienen_ruc(self):
        evento = limpiar_evento({'extra': {'construction': 'a', 'ruc_empresa': 'b', 'RUC': 'c'}}, {})
        self.assertEqual(evento['extra'], {'construction': 'a', 'ruc_empresa': FILTRADO, 'RUC': FILTRADO})

    def test_evento_sin_secciones_o_con_tipos_raros_no_falla(self):
        self.assertEqual(limpiar_evento({}, {}), {})
        evento = {'request': {'data': 'texto', 'headers': None}, 'extra': [1, {'password': 'x'}]}
        self.assertEqual(limpiar_evento(evento, {}),
                         {'request': {'data': 'texto', 'headers': None}, 'extra': [1, {'password': FILTRADO}]})


class EventosDeSeguridadLlegaranASentryTests(TestCase):
    """S1: ruta trampa y login fallido pasan por el handler de Sentry del logger 'seguridad'."""

    def setUp(self):
        self.addCleanup(sentry_mod._quitar_handler_seguridad)
        with mock.patch('sentry_sdk.init'):
            configurar_sentry('https://clave@o0.ingest.sentry.io/1')

    def test_ruta_trampa_y_login_fallido_llegan_al_handler(self):
        from sentry_sdk.integrations.logging import EventHandler
        with mock.patch.object(EventHandler, 'emit') as emit:
            self.client.get('/admin/')
            self.client.post('/login/', {'username': 'nadie', 'password': 'x'})
        self.assertEqual(emit.call_count, 2)
