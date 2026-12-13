"""Fase 2 · T3: motor (menú -> respuestas guardadas -> IA solo para texto libre) y webhook con firma."""
import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from empresas.models import Empresa, Plan, SuscripcionEmpresa

from . import motor
from .adaptadores.ia import ErrorIA, IAFalsa, RespuestaIA
from .adaptadores.whatsapp import WhatsAppFalso
from .models import (
    CanalWhatsApp, ConfigAsistente, ConsumoIA, LimiteAsistentePlan, MensajeRecibido, RespuestaGuardada,
)

SECRETO = 'app-secret-de-prueba'
VERIFICAR = 'token-de-verificacion'
FALSOS = dict(
    ASISTENTE_ACTIVO=True, WHATSAPP_APP_SECRET=SECRETO, WHATSAPP_VERIFY_TOKEN=VERIFICAR,
    WHATSAPP_ADAPTADOR='asistente.adaptadores.whatsapp.WhatsAppFalso',
    ASISTENTE_IA_PROVEEDOR='asistente.adaptadores.ia.IAFalsa',
)


def crear_empresa_con_asistente(slug, phone_number_id, habilitado=True):
    plan = Plan.objects.create(nombre=f'Pro {slug}')
    LimiteAsistentePlan.objects.create(plan=plan, incluye_asistente=True, tokens_dia=10_000, tokens_mes=100_000,
                                       costo_mes_usd=Decimal('5'))
    empresa = Empresa.objects.create(nombre=slug.title(), slug=slug)
    ahora = timezone.now()
    SuscripcionEmpresa.objects.create(empresa=empresa, plan=plan, fecha_inicio=ahora,
                                      fecha_vencimiento=ahora + timedelta(days=30))
    CanalWhatsApp.objects.create(empresa=empresa, phone_number_id=phone_number_id, token='EAAG-token',
                                 numero_dueno='593991234567')
    ConfigAsistente.objects.create(empresa=empresa, habilitado=habilitado)
    return empresa


def evento(phone_number_id, wamid='wamid.A1', texto='hola', interactivo=None):
    mensaje = {'from': '593990000001', 'id': wamid, 'timestamp': '1', 'type': 'text', 'text': {'body': texto}}
    if interactivo:
        mensaje = {'from': '593990000001', 'id': wamid, 'timestamp': '1', 'type': 'interactive',
                   'interactive': interactivo}
    return {'object': 'whatsapp_business_account', 'entry': [{'id': 'w', 'changes': [{'field': 'messages', 'value': {
        'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': phone_number_id},
        'messages': [mensaje]}}]}]}


def firmar(cuerpo, secreto=SECRETO):
    return 'sha256=' + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()


@override_settings(**FALSOS)
class MotorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa = crear_empresa_con_asistente('tienda-a', '111')
        cls.otra = crear_empresa_con_asistente('tienda-b', '222')
        cls.horario = RespuestaGuardada.objects.create(
            empresa=cls.empresa, titulo='Horario', palabras_clave='horario, abren', respuesta='De 9 a 18.')
        cls.ajena = RespuestaGuardada.objects.create(
            empresa=cls.otra, titulo='Secreto', palabras_clave='secreto', respuesta='Dato de la tienda B.')

    def setUp(self):
        IAFalsa.reiniciar()
        self.config = ConfigAsistente.objects.get(empresa=self.empresa)

    def test_un_saludo_responde_el_menu_sin_ia(self):
        r = motor.procesar(self.config, texto='Hola!')
        self.assertEqual(r.tipo, 'menu')
        self.assertIn((f'r{self.horario.pk}', 'Horario'), r.botones)
        self.assertEqual(IAFalsa.llamadas, [])

    def test_una_palabra_clave_responde_la_guardada_sin_ia(self):
        r = motor.procesar(self.config, texto='¿a qué hora ABREN?')
        self.assertEqual((r.tipo, r.texto), ('guardada', 'De 9 a 18.'))
        self.assertEqual(IAFalsa.llamadas, [])

    def test_un_boton_responde_la_guardada(self):
        r = motor.procesar(self.config, id_opcion=f'r{self.horario.pk}')
        self.assertEqual(r.texto, 'De 9 a 18.')

    def test_el_boton_de_otra_empresa_no_filtra_su_respuesta(self):
        r = motor.procesar(self.config, id_opcion=f'r{self.ajena.pk}')
        self.assertNotIn('tienda B', r.texto)
        self.assertEqual(r.tipo, 'menu')

    def test_el_texto_libre_usa_la_ia_con_datos_solo_de_esta_empresa_y_registra_el_consumo(self):
        IAFalsa.respuesta = RespuestaIA(texto='Tenemos camisas.', tokens_entrada=300, tokens_salida=40, modelo='m')
        r = motor.procesar(self.config, texto='¿tienen camisas azules?')
        self.assertEqual((r.tipo, r.texto), ('ia', 'Tenemos camisas.'))
        sistema = IAFalsa.llamadas[0]['sistema']
        self.assertIn('De 9 a 18.', sistema)
        self.assertNotIn('Dato de la tienda B.', sistema)
        consumo = ConsumoIA.objects.get(empresa=self.empresa)
        self.assertEqual((consumo.tokens_entrada, consumo.tokens_salida, consumo.resultado), (300, 40, 'ok'))

    def test_si_la_ia_falla_pasa_con_una_persona_y_registra_el_error(self):
        IAFalsa.fallo = ErrorIA('caída')
        r = motor.procesar(self.config, texto='¿tienen camisas azules?')
        self.assertEqual(r.tipo, 'derivado')
        self.assertEqual(ConsumoIA.objects.get(empresa=self.empresa).resultado, 'error')

    def test_al_llegar_al_limite_no_llama_a_la_ia_y_ofrece_el_menu(self):
        ConsumoIA.objects.create(empresa=self.empresa, proveedor='f', modelo='m', tokens_entrada=10_000,
                                 resultado='ok')
        r = motor.procesar(self.config, texto='¿tienen camisas azules?')
        self.assertEqual(r.tipo, 'derivado')
        self.assertTrue(r.botones)
        self.assertEqual(IAFalsa.llamadas, [])


@override_settings(**FALSOS)
class WebhookTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa = crear_empresa_con_asistente('tienda-a', '111')
        cls.apagada = crear_empresa_con_asistente('tienda-b', '222', habilitado=False)
        RespuestaGuardada.objects.create(empresa=cls.empresa, titulo='Horario', respuesta='De 9 a 18.')

    def setUp(self):
        WhatsAppFalso.reiniciar()
        IAFalsa.reiniciar()
        self.url = reverse('webhook_whatsapp')

    def post(self, datos, firma=None, cuerpo=None):
        cuerpo = cuerpo if cuerpo is not None else json.dumps(datos).encode()
        return self.client.post(self.url, data=cuerpo, content_type='application/json',
                                HTTP_X_HUB_SIGNATURE_256=firma if firma is not None else firmar(cuerpo))

    @override_settings(ASISTENTE_ACTIVO=False)
    def test_sin_el_interruptor_global_el_webhook_no_existe(self):
        self.assertEqual(self.client.get(self.url, {'hub.mode': 'subscribe', 'hub.verify_token': VERIFICAR,
                                                    'hub.challenge': '42'}).status_code, 404)
        self.assertEqual(self.post(evento('111')).status_code, 404)
        self.assertFalse(MensajeRecibido.objects.exists())

    def test_la_suscripcion_devuelve_el_challenge_con_el_token_correcto(self):
        r = self.client.get(self.url, {'hub.mode': 'subscribe', 'hub.verify_token': VERIFICAR, 'hub.challenge': '42'})
        self.assertEqual((r.status_code, r.content), (200, b'42'))

    def test_la_suscripcion_con_token_incorrecto_da_403(self):
        r = self.client.get(self.url, {'hub.mode': 'subscribe', 'hub.verify_token': 'otro', 'hub.challenge': '42'})
        self.assertEqual(r.status_code, 403)

    @override_settings(WHATSAPP_VERIFY_TOKEN='')
    def test_sin_token_configurado_la_suscripcion_da_403(self):
        r = self.client.get(self.url, {'hub.mode': 'subscribe', 'hub.verify_token': '', 'hub.challenge': '42'})
        self.assertEqual(r.status_code, 403)

    def test_sin_firma_o_con_firma_incorrecta_da_403_y_no_guarda_nada(self):
        self.assertEqual(self.post(evento('111'), firma='').status_code, 403)
        self.assertEqual(self.post(evento('111'), firma=firmar(b'otro cuerpo')).status_code, 403)
        cuerpo = json.dumps(evento('111')).encode()
        self.assertEqual(self.post(None, cuerpo=cuerpo, firma=firmar(cuerpo, 'otro-secreto')).status_code, 403)
        self.assertFalse(MensajeRecibido.objects.exists())
        self.assertEqual(WhatsAppFalso.enviados, [])

    @override_settings(WHATSAPP_APP_SECRET='')
    def test_sin_app_secret_configurado_rechaza_todo(self):
        cuerpo = json.dumps(evento('111')).encode()
        self.assertEqual(self.post(None, cuerpo=cuerpo, firma=firmar(cuerpo, '')).status_code, 403)
        self.assertFalse(MensajeRecibido.objects.exists())

    def test_json_invalido_con_firma_correcta_da_400(self):
        self.assertEqual(self.post(None, cuerpo=b'{no es json').status_code, 400)

    def test_un_mensaje_valido_se_guarda_y_responde_el_menu(self):
        r = self.post(evento('111'))
        self.assertEqual(r.status_code, 200)
        mensaje = MensajeRecibido.objects.get()
        self.assertEqual((mensaje.empresa, mensaje.respondido_con), (self.empresa, 'menu'))
        self.assertEqual(len(WhatsAppFalso.enviados), 1)
        self.assertEqual(WhatsAppFalso.enviados[0]['tipo'], 'button')
        self.assertEqual(WhatsAppFalso.enviados[0]['numero'], '593990000001')

    def test_meta_reintenta_el_mismo_mensaje_y_no_se_responde_dos_veces(self):
        self.post(evento('111'))
        self.assertEqual(self.post(evento('111')).status_code, 200)
        self.assertEqual(MensajeRecibido.objects.count(), 1)
        self.assertEqual(len(WhatsAppFalso.enviados), 1)

    def test_una_empresa_con_el_asistente_apagado_no_responde(self):
        self.assertEqual(self.post(evento('222', wamid='wamid.B1')).status_code, 200)
        self.assertEqual(MensajeRecibido.objects.get().respondido_con, 'ignorado')
        self.assertEqual(WhatsAppFalso.enviados, [])

    def test_un_numero_desconocido_se_ignora(self):
        self.assertEqual(self.post(evento('999')).status_code, 200)
        self.assertFalse(MensajeRecibido.objects.exists())

    def test_la_respuesta_de_un_boton_llega_al_motor(self):
        horario = RespuestaGuardada.objects.get(empresa=self.empresa)
        self.post(evento('111', interactivo={'type': 'button_reply',
                                              'button_reply': {'id': f'r{horario.pk}', 'title': 'Horario'}}))
        self.assertEqual(WhatsAppFalso.enviados[0]['texto'], 'De 9 a 18.')
        self.assertEqual(MensajeRecibido.objects.get().respondido_con, 'guardada')


@override_settings(**FALSOS)
class WebhookRobustezTests(TestCase):
    """Regresiones de la verificación independiente: nada de 500 ni mensajes perdidos."""

    @classmethod
    def setUpTestData(cls):
        cls.empresa = crear_empresa_con_asistente('tienda-a', '111')

    def setUp(self):
        WhatsAppFalso.reiniciar()
        IAFalsa.reiniciar()
        self.url = reverse('webhook_whatsapp')

    def post_crudo(self, datos):
        cuerpo = json.dumps(datos).encode()
        return self.client.post(self.url, data=cuerpo, content_type='application/json',
                                HTTP_X_HUB_SIGNATURE_256=firmar(cuerpo))

    def test_firma_no_ascii_da_403(self):
        cuerpo = json.dumps(evento('111')).encode()
        r = self.client.post(self.url, data=cuerpo, content_type='application/json',
                             HTTP_X_HUB_SIGNATURE_256='sha256=é')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(MensajeRecibido.objects.exists())

    def test_fallo_inesperado_de_ia_responde_y_no_pierde_el_mensaje(self):
        IAFalsa.fallo = RuntimeError('inesperado')
        r = self.post_crudo(evento('111', texto='¿tienen camisas azules?'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(MensajeRecibido.objects.get().respondido_con, 'derivado')
        self.assertEqual(len(WhatsAppFalso.enviados), 1)

    def test_payloads_mal_formados_no_dan_500(self):
        base = evento('111')
        valor = base['entry'][0]['changes'][0]['value']
        casos = [
            {**valor, 'messages': 5},
            {**valor, 'metadata': 'texto'},
            {**valor, 'messages': [{'from': '5939', 'id': 'w1', 'type': 'text', 'text': 'cadena'}]},
            {**valor, 'messages': [{'from': '5939', 'id': 'w2', 'type': 'text', 'text': {'body': None}}]},
            {**valor, 'messages': [{'from': '5939', 'id': 'w3', 'type': 'text', 'text': {'body': 7}}]},
            {**valor, 'messages': [{'from': '5939', 'id': 'w4', 'type': 'interactive', 'interactive': 'x'}]},
            {**valor, 'messages': [{'from': '5939', 'id': 'w5', 'type': 'interactive',
                                    'interactive': {'button_reply': 'x'}}]},
            {**valor, 'messages': [{'from': '5939', 'id': 'w6', 'type': 'interactive',
                                    'interactive': {'button_reply': {'id': 1, 'title': 2}}}]},
        ]
        for v in casos:
            datos = {'object': 'whatsapp_business_account', 'entry': [{'changes': [{'value': v}]}]}
            with self.subTest(valor=v):
                self.assertIn(self.post_crudo(datos).status_code, (200, 400))
        for datos in ({'entry': 'x'}, {'entry': [{'changes': 'x'}]}, [1, 2]):
            with self.subTest(datos=datos):
                self.assertIn(self.post_crudo(datos).status_code, (200, 400))

    def test_phone_number_id_unico(self):
        otra = Empresa.objects.create(nombre='Otra', slug='otra')
        canal = CanalWhatsApp(empresa=otra, phone_number_id='111', token='EAAG-x', numero_dueno='593991234567')
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            canal.full_clean()
