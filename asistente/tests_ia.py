"""Fase 2 · T2: proveedor de IA intercambiable y botones/listas de WhatsApp (sin red)."""
from unittest import mock

import requests
from django.test import SimpleTestCase, TestCase, override_settings

from empresas.models import Empresa

from .adaptadores import ia
from .adaptadores.whatsapp import ErrorPermanente, WhatsAppCloud, WhatsAppFalso
from .models import CanalWhatsApp

CLAVE = 'AIza-clave-secreta-de-prueba'


def respuesta(status=200, cuerpo=None):
    r = mock.Mock(status_code=status)
    r.json.return_value = cuerpo if cuerpo is not None else {}
    return r


GEMINI_OK = {
    'candidates': [{'content': {'parts': [{'text': '{"productos": [{"id": 3, "cantidad": 2}]}'}]}}],
    'usageMetadata': {'promptTokenCount': 120, 'candidatesTokenCount': 15},
}


class ProveedorPorDefectoTests(SimpleTestCase):
    def test_por_defecto_el_proveedor_esta_desactivado_y_no_usa_la_red(self):
        proveedor = ia.obtener_proveedor()
        self.assertIsInstance(proveedor, ia.IADesactivada)
        with mock.patch('requests.post') as post, self.assertRaises(ia.ErrorIA):
            proveedor.generar('sistema', 'hola')
        post.assert_not_called()

    @override_settings(ASISTENTE_IA_PROVEEDOR='asistente.adaptadores.ia.IAFalsa')
    def test_se_cambia_de_proveedor_solo_con_la_configuracion(self):
        self.assertIsInstance(ia.obtener_proveedor(), ia.IAFalsa)


@override_settings(GEMINI_API_KEY=CLAVE, ASISTENTE_IA_MODELO='modelo-x')
class GeminiTests(SimpleTestCase):
    def test_pide_json_y_devuelve_datos_y_tokens(self):
        with mock.patch('requests.post', return_value=respuesta(200, GEMINI_OK)) as post:
            r = ia.GeminiAPI().generar('Eres el asistente', 'quiero 2 camisas', esquema={'type': 'object'})
        self.assertEqual(r.datos, {'productos': [{'id': 3, 'cantidad': 2}]})
        self.assertEqual((r.tokens_entrada, r.tokens_salida, r.modelo), (120, 15, 'modelo-x'))
        url = post.call_args.args[0]
        self.assertIn('/models/modelo-x:generateContent', url)
        self.assertNotIn(CLAVE, url)  # la clave va en la cabecera, no en la URL
        self.assertEqual(post.call_args.kwargs['headers']['x-goog-api-key'], CLAVE)
        cuerpo = post.call_args.kwargs['json']
        self.assertEqual(cuerpo['generationConfig']['responseMimeType'], 'application/json')
        self.assertLessEqual(post.call_args.kwargs['timeout'], 10)

    def test_sin_clave_falla_antes_de_llamar(self):
        with override_settings(GEMINI_API_KEY=''), mock.patch('requests.post') as post:
            with self.assertRaises(ia.ErrorIA):
                ia.GeminiAPI().generar('s', 'm')
        post.assert_not_called()

    def test_un_error_http_no_filtra_la_clave(self):
        cuerpo = {'error': {'code': 400, 'message': f'API key {CLAVE} not valid'}}
        with mock.patch('requests.post', return_value=respuesta(400, cuerpo)):
            with self.assertRaises(ia.ErrorIA) as ctx:
                ia.GeminiAPI().generar('s', 'm')
        self.assertNotIn(CLAVE, str(ctx.exception))

    def test_tiempo_agotado_es_error_de_ia(self):
        with mock.patch('requests.post', side_effect=requests.Timeout('x')):
            with self.assertRaises(ia.ErrorIA):
                ia.GeminiAPI().generar('s', 'm')

    def test_json_invalido_en_la_respuesta_es_error_de_ia(self):
        malo = {'candidates': [{'content': {'parts': [{'text': 'no es json'}]}}], 'usageMetadata': {}}
        with mock.patch('requests.post', return_value=respuesta(200, malo)):
            with self.assertRaises(ia.ErrorIA):
                ia.GeminiAPI().generar('s', 'm', esquema={'type': 'object'})


class BotonesYListasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        empresa = Empresa.objects.create(nombre='Tienda A', slug='tienda-a')
        cls.canal = CanalWhatsApp.objects.create(
            empresa=empresa, phone_number_id='123', token='EAAG-token', numero_dueno='593991234567',
        )

    def test_botones_arma_el_mensaje_interactivo(self):
        with mock.patch('requests.post', return_value=respuesta(200, {'messages': [{'id': 'wamid.1'}]})) as post:
            WhatsAppCloud().enviar_botones(self.canal, '593990000000', 'Elige', [('a', 'Horario'), ('b', 'Pagos')])
        cuerpo = post.call_args.kwargs['json']
        self.assertEqual(cuerpo['type'], 'interactive')
        self.assertEqual(cuerpo['interactive']['type'], 'button')
        self.assertEqual(cuerpo['interactive']['action']['buttons'][1],
                         {'type': 'reply', 'reply': {'id': 'b', 'title': 'Pagos'}})

    def test_mas_de_3_botones_o_titulos_largos_se_rechazan_sin_llamar(self):
        with mock.patch('requests.post') as post:
            with self.assertRaises(ErrorPermanente):
                WhatsAppCloud().enviar_botones(self.canal, '5939', 't', [(str(i), 'x') for i in range(4)])
            with self.assertRaises(ErrorPermanente):
                WhatsAppCloud().enviar_botones(self.canal, '5939', 't', [('a', 'x' * 21)])
        post.assert_not_called()

    def test_lista_arma_filas_con_descripcion(self):
        with mock.patch('requests.post', return_value=respuesta(200, {'messages': [{'id': 'wamid.2'}]})) as post:
            WhatsAppCloud().enviar_lista(self.canal, '5939', 'Menú', 'Ver opciones',
                                         [('r1', 'Horario', 'Cuándo abrimos')])
        interactivo = post.call_args.kwargs['json']['interactive']
        self.assertEqual(interactivo['type'], 'list')
        self.assertEqual(interactivo['action']['button'], 'Ver opciones')
        self.assertEqual(interactivo['action']['sections'][0]['rows'][0],
                         {'id': 'r1', 'title': 'Horario', 'description': 'Cuándo abrimos'})

    def test_mas_de_10_filas_se_rechaza(self):
        with self.assertRaises(ErrorPermanente):
            WhatsAppCloud().enviar_lista(self.canal, '5939', 'Menú', 'Ver', [(str(i), 'x', '') for i in range(11)])

    def test_el_falso_registra_botones_y_listas(self):
        WhatsAppFalso.reiniciar()
        falso = WhatsAppFalso()
        falso.enviar_botones(self.canal, '5939', 'Elige', [('a', 'Horario')])
        falso.enviar_lista(self.canal, '5939', 'Menú', 'Ver', [('r', 'Pagos', '')])
        self.assertEqual([e['tipo'] for e in WhatsAppFalso.enviados], ['button', 'list'])
        self.assertEqual(WhatsAppFalso.enviados[0]['opciones'], [('a', 'Horario')])


@override_settings(GEMINI_API_KEY=CLAVE)
class GeminiTokensRaros(SimpleTestCase):
    def test_gemini_tokens_no_numericos_es_error_ia(self):
        malo = {'candidates': [{'content': {'parts': [{'text': 'hola'}]}}],
                'usageMetadata': {'promptTokenCount': 'abc'}}
        with mock.patch('requests.post', return_value=respuesta(200, malo)):
            with self.assertRaises(ia.ErrorIA):
                ia.GeminiAPI().generar('s', 'm')
