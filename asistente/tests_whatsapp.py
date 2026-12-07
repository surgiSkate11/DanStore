"""Pruebas del adaptador de WhatsApp (4.2.0). Nunca se llama a Meta: requests.post va simulado."""
import logging
from unittest import mock

import requests
from django.test import SimpleTestCase, TestCase, override_settings

from empresas.models import Empresa

from .adaptadores.whatsapp import (
    ErrorPermanente, ErrorTemporal, ErrorWhatsApp, WhatsAppCloud, WhatsAppFalso, obtener_adaptador,
)
from .models import CanalWhatsApp

TOKEN = 'token-falso'
POST = 'asistente.adaptadores.whatsapp.requests.post'
LOGGER = 'asistente.adaptadores.whatsapp'


def respuesta(status=200, cuerpo=None):
    r = mock.Mock()
    r.status_code = status
    r.json.return_value = cuerpo if cuerpo is not None else {}
    return r


def respuesta_error(status, codigo, mensaje):
    return respuesta(status, {'error': {'message': mensaje, 'type': 'OAuthException', 'code': codigo}})


OK = {'messaging_product': 'whatsapp', 'contacts': [{'wa_id': '593991234567'}], 'messages': [{'id': 'wamid.ABC'}]}


class CanalFalsoMixin:
    @classmethod
    def setUpTestData(cls):
        cls.empresa = Empresa.objects.create(nombre='Tienda A', slug='tienda-a')
        cls.canal = CanalWhatsApp.objects.create(
            empresa=cls.empresa, phone_number_id='123', token=TOKEN, numero_dueno='593991234567',
        )


@override_settings(WHATSAPP_API_VERSION='v21.0')
class WhatsAppCloudEnvioTests(CanalFalsoMixin, TestCase):
    def test_enviar_texto_usa_url_cabecera_y_cuerpo_correctos(self):
        with mock.patch(POST, return_value=respuesta(200, OK)) as post:
            WhatsAppCloud().enviar_texto(self.canal, '593991234567', 'Hola')
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://graph.facebook.com/v21.0/123/messages')
        self.assertEqual(kwargs['headers']['Authorization'], f'Bearer {TOKEN}')
        self.assertEqual(kwargs['json'], {
            'messaging_product': 'whatsapp', 'to': '593991234567', 'type': 'text',
            'text': {'body': 'Hola'},
        })
        self.assertGreater(kwargs['timeout'], 0)

    def test_el_tiempo_limite_de_cada_envio_es_de_5_segundos(self):
        with mock.patch(POST, return_value=respuesta(200, OK)) as post:
            WhatsAppCloud().enviar_texto(self.canal, '593991234567', 'Hola')
        self.assertEqual(post.call_args.kwargs['timeout'], 5)

    def test_enviar_plantilla_lleva_idioma_y_parametros_de_texto_en_el_cuerpo(self):
        with mock.patch(POST, return_value=respuesta(200, OK)) as post:
            WhatsAppCloud().enviar_plantilla(
                self.canal, '593991234567', 'aviso_pedido_pagado', 'es', ['2 x Pan', '$5.60', '15:30'],
            )
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://graph.facebook.com/v21.0/123/messages')
        self.assertEqual(kwargs['headers']['Authorization'], f'Bearer {TOKEN}')
        self.assertEqual(kwargs['json'], {
            'messaging_product': 'whatsapp', 'to': '593991234567', 'type': 'template',
            'template': {
                'name': 'aviso_pedido_pagado',
                'language': {'code': 'es'},
                'components': [{'type': 'body', 'parameters': [
                    {'type': 'text', 'text': '2 x Pan'},
                    {'type': 'text', 'text': '$5.60'},
                    {'type': 'text', 'text': '15:30'},
                ]}],
            },
        })
        self.assertGreater(kwargs['timeout'], 0)

    def test_devuelve_el_id_del_mensaje(self):
        with mock.patch(POST, return_value=respuesta(200, OK)):
            self.assertEqual(WhatsAppCloud().enviar_texto(self.canal, '593991234567', 'Hola'), 'wamid.ABC')
            self.assertEqual(
                WhatsAppCloud().enviar_plantilla(self.canal, '593991234567', 'p', 'es', ['a']), 'wamid.ABC',
            )

    def test_respuesta_exitosa_sin_id_es_error_permanente(self):
        with mock.patch(POST, return_value=respuesta(200, {})):
            with self.assertRaises(ErrorPermanente):
                WhatsAppCloud().enviar_texto(self.canal, '593991234567', 'Hola')

    def test_usa_la_version_de_la_configuracion(self):
        with override_settings(WHATSAPP_API_VERSION='v99.0'):
            with mock.patch(POST, return_value=respuesta(200, OK)) as post:
                WhatsAppCloud().enviar_texto(self.canal, '593991234567', 'Hola')
        self.assertIn('/v99.0/123/messages', post.call_args[0][0])


class WhatsAppCloudErroresTests(CanalFalsoMixin, TestCase):
    def enviar(self, **mock_kwargs):
        with mock.patch(POST, **mock_kwargs):
            return WhatsAppCloud().enviar_texto(self.canal, '593991234567', 'Hola')

    def test_jerarquia_de_errores(self):
        self.assertTrue(issubclass(ErrorTemporal, ErrorWhatsApp))
        self.assertTrue(issubclass(ErrorPermanente, ErrorWhatsApp))
        self.assertFalse(issubclass(ErrorTemporal, ErrorPermanente))

    def test_timeout_es_temporal(self):
        with self.assertRaises(ErrorTemporal):
            self.enviar(side_effect=requests.Timeout('lento'))

    def test_error_de_conexion_es_temporal(self):
        with self.assertRaises(ErrorTemporal):
            self.enviar(side_effect=requests.ConnectionError('sin red'))

    def test_429_es_temporal(self):
        with self.assertRaises(ErrorTemporal) as ctx:
            self.enviar(return_value=respuesta_error(429, 130429, 'Rate limit hit'))
        self.assertIn('429', str(ctx.exception))

    def test_500_es_temporal(self):
        with self.assertRaises(ErrorTemporal) as ctx:
            self.enviar(return_value=respuesta_error(500, 2, 'Service unavailable'))
        self.assertIn('500', str(ctx.exception))

    def test_5xx_con_cuerpo_ilegible_es_temporal(self):
        r = respuesta(503)
        r.json.side_effect = ValueError('no es json')
        with self.assertRaises(ErrorTemporal):
            self.enviar(return_value=r)

    def test_400_es_permanente_y_trae_el_codigo_de_meta(self):
        with self.assertRaises(ErrorPermanente) as ctx:
            self.enviar(return_value=respuesta_error(400, 131030, 'Recipient phone number not in allowed list'))
        mensaje = str(ctx.exception)
        self.assertIn('400', mensaje)
        self.assertIn('131030', mensaje)
        self.assertIn('Recipient phone number not in allowed list', mensaje)

    def test_401_es_permanente_y_trae_el_codigo_de_meta(self):
        with self.assertRaises(ErrorPermanente) as ctx:
            self.enviar(return_value=respuesta_error(401, 190, 'Invalid OAuth access token'))
        self.assertIn('401', str(ctx.exception))
        self.assertIn('190', str(ctx.exception))

    def test_los_mensajes_estan_en_espanol(self):
        with self.assertRaises(ErrorWhatsApp) as ctx:
            self.enviar(return_value=respuesta_error(401, 190, 'Invalid OAuth access token'))
        self.assertIn('WhatsApp', str(ctx.exception))
        self.assertIn('rechaz', str(ctx.exception))

    def test_sin_canal_es_permanente_y_no_llama_a_meta(self):
        with mock.patch(POST) as post:
            with self.assertRaises(ErrorPermanente):
                WhatsAppCloud().enviar_texto(None, '593991234567', 'Hola')
        post.assert_not_called()

    def test_canal_sin_token_es_permanente_y_no_llama_a_meta(self):
        canal = CanalWhatsApp(empresa=self.empresa, phone_number_id='123', token='', numero_dueno='593991234567')
        with mock.patch(POST) as post:
            with self.assertRaises(ErrorPermanente):
                WhatsAppCloud().enviar_texto(canal, '593991234567', 'Hola')
        post.assert_not_called()

    def test_el_token_nunca_aparece_en_excepciones_ni_registros(self):
        casos = [
            dict(return_value=respuesta_error(401, 190, f'Invalid token {TOKEN}')),
            dict(return_value=respuesta_error(500, 2, f'Fallo con {TOKEN}')),
            dict(return_value=respuesta_error(429, 130429, 'Rate limit')),
            dict(side_effect=requests.Timeout(f'Bearer {TOKEN}')),
            dict(side_effect=requests.ConnectionError(f'Bearer {TOKEN}')),
        ]
        for i, caso in enumerate(casos):
            with self.subTest(caso=i):
                with self.assertLogs(LOGGER, level='DEBUG') as registros:
                    with self.assertRaises(ErrorWhatsApp) as ctx:
                        self.enviar(**caso)
                salida = '\n'.join(registros.output) + str(ctx.exception) + repr(ctx.exception)
                self.assertNotIn(TOKEN, salida)
                self.assertNotIn('Bearer', salida)
                self.assertTrue(ctx.exception.__context__ is None or ctx.exception.__suppress_context__)

    def test_un_envio_correcto_tampoco_registra_el_token(self):
        with self.assertLogs(LOGGER, level='DEBUG') as registros:
            logging.getLogger(LOGGER).debug('marca')
            self.enviar(return_value=respuesta(200, OK))
        self.assertNotIn(TOKEN, '\n'.join(registros.output))


class WhatsAppFalsoTests(CanalFalsoMixin, TestCase):
    def setUp(self):
        WhatsAppFalso.reiniciar()
        self.addCleanup(WhatsAppFalso.reiniciar)

    def test_registra_texto_y_plantilla_sin_llamar_a_la_red(self):
        with mock.patch(POST) as post:
            a = WhatsAppFalso()
            id1 = a.enviar_texto(self.canal, '593991234567', 'Hola')
            id2 = a.enviar_plantilla(self.canal, '593991234567', 'aviso', 'es', ['x', 'y'])
        post.assert_not_called()
        self.assertNotEqual(id1, id2)
        self.assertEqual(len(WhatsAppFalso.enviados), 2)
        texto, plantilla = WhatsAppFalso.enviados
        self.assertEqual(texto, {
            'empresa_id': self.empresa.id, 'numero': '593991234567', 'tipo': 'text', 'texto': 'Hola',
            'plantilla': None, 'idioma': None, 'parametros': None, 'id': id1,
        })
        self.assertEqual(plantilla['tipo'], 'template')
        self.assertEqual(plantilla['plantilla'], 'aviso')
        self.assertEqual(plantilla['idioma'], 'es')
        self.assertEqual(plantilla['parametros'], ['x', 'y'])
        self.assertEqual(plantilla['empresa_id'], self.empresa.id)

    def test_los_registros_se_ven_desde_otra_instancia(self):
        WhatsAppFalso().enviar_texto(self.canal, '593991234567', 'Hola')
        self.assertEqual(len(WhatsAppFalso().enviados), 1)

    def test_puede_fallar_a_pedido_y_no_registra_el_envio(self):
        WhatsAppFalso.fallar(ErrorTemporal('caído'))
        with self.assertRaises(ErrorTemporal):
            WhatsAppFalso().enviar_texto(self.canal, '593991234567', 'Hola')
        self.assertEqual(WhatsAppFalso.enviados, [])
        self.assertEqual(WhatsAppFalso.intentos, 1)

    def test_puede_fallar_un_numero_de_veces_y_luego_enviar(self):
        WhatsAppFalso.fallar(ErrorTemporal('caído'), veces=2)
        a = WhatsAppFalso()
        for _ in range(2):
            with self.assertRaises(ErrorTemporal):
                a.enviar_plantilla(self.canal, '593991234567', 'aviso', 'es', [])
        a.enviar_plantilla(self.canal, '593991234567', 'aviso', 'es', [])
        self.assertEqual(len(WhatsAppFalso.enviados), 1)
        self.assertEqual(WhatsAppFalso.intentos, 3)

    def test_reiniciar_limpia_envios_y_fallos(self):
        WhatsAppFalso.fallar(ErrorPermanente('no'))
        WhatsAppFalso.reiniciar()
        WhatsAppFalso().enviar_texto(self.canal, '593991234567', 'Hola')
        self.assertEqual(len(WhatsAppFalso.enviados), 1)

    def test_sin_canal_falla_como_el_real(self):
        with self.assertRaises(ErrorPermanente):
            WhatsAppFalso().enviar_texto(None, '593991234567', 'Hola')


class ObtenerAdaptadorTests(SimpleTestCase):
    def test_por_defecto_es_el_real(self):
        self.assertIsInstance(obtener_adaptador(), WhatsAppCloud)

    def test_respeta_la_configuracion(self):
        with override_settings(WHATSAPP_ADAPTADOR='asistente.adaptadores.whatsapp.WhatsAppFalso'):
            self.assertIsInstance(obtener_adaptador(), WhatsAppFalso)

    def test_ruta_invalida_es_un_error_claro(self):
        with override_settings(WHATSAPP_ADAPTADOR='asistente.adaptadores.whatsapp.NoExiste'):
            with self.assertRaises(ImportError):
                obtener_adaptador()

    def test_ajustes_por_defecto(self):
        from django.conf import settings
        self.assertEqual(settings.WHATSAPP_ADAPTADOR, 'asistente.adaptadores.whatsapp.WhatsAppCloud')
        self.assertEqual(settings.WHATSAPP_API_VERSION, 'v21.0')
        self.assertEqual(settings.WHATSAPP_PLANTILLA_AVISO_PEDIDO, 'aviso_pedido_pagado')
        self.assertEqual(settings.WHATSAPP_PLANTILLA_IDIOMA, 'es')
