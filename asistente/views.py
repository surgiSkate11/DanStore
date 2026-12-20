"""Webhook de WhatsApp Cloud API (Fase 2). APAGADO: sin ASISTENTE_ACTIVO responde 404.

Seguridad:
- GET (suscripción): devuelve hub.challenge solo si hub.verify_token coincide (comparación constante).
- POST: verifica X-Hub-Signature-256 (HMAC-SHA256 del cuerpo crudo con el app secret). Sin secreto
  configurado o con firma inválida: 403 y no se guarda nada (falla cerrado).
- La empresa sale SOLO del phone_number_id del canal registrado, nunca del contenido del mensaje.
- Meta reintenta: cada wamid se procesa una sola vez (MensajeRecibido.wamid es único).
Pendiente antes de activar: responder en < 2 s y procesar en segundo plano (ver el documento).
"""
import hashlib
import hmac
import json
import logging

from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import conf, motor
from .adaptadores.whatsapp import obtener_adaptador
from .models import CanalWhatsApp, ConfigAsistente, MensajeRecibido

logger = logging.getLogger(__name__)


def firma_valida(cuerpo, firma):
    secreto = conf.app_secret()
    if not secreto or not firma or not firma.startswith('sha256='):
        return False
    esperada = 'sha256=' + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()
    try:
        return hmac.compare_digest(esperada.encode(), firma.encode('ascii'))
    except (UnicodeEncodeError, TypeError):
        return False  # firma no ASCII: inválida, nunca 500


def _suscripcion(request):
    esperado = conf.verify_token()
    recibido = request.GET.get('hub.verify_token', '')
    if (request.GET.get('hub.mode') == 'subscribe' and esperado
            and hmac.compare_digest(esperado.encode(), recibido.encode())):
        return HttpResponse(request.GET.get('hub.challenge', ''), content_type='text/plain')
    return HttpResponseForbidden()


def _dict(valor):
    return valor if isinstance(valor, dict) else {}


def _texto(valor):
    return valor if isinstance(valor, str) else ''


def _contenido(mensaje):
    """(texto, id_opcion) de un mensaje de texto o de una respuesta a botón/lista. Tolera tipos raros."""
    if mensaje.get('type') == 'text':
        return _texto(_dict(mensaje.get('text')).get('body')), None
    if mensaje.get('type') == 'interactive':
        interactivo = _dict(mensaje.get('interactive'))
        respuesta = _dict(interactivo.get('button_reply')) or _dict(interactivo.get('list_reply'))
        id_opcion = respuesta.get('id')
        return _texto(respuesta.get('title')), (str(id_opcion) if id_opcion not in (None, '') else None)
    return '', None


def _atender(canal, config, mensaje):
    wamid, numero = str(mensaje.get('id') or ''), str(mensaje.get('from') or '')
    if not wamid or not numero:
        return
    texto, id_opcion = _contenido(mensaje)
    try:
        with transaction.atomic():
            registro = MensajeRecibido.objects.create(
                empresa=canal.empresa, wamid=wamid[:200], numero=numero[:25],
                tipo=str(mensaje.get('type') or '')[:20], texto=texto[:4096])
    except IntegrityError:
        return  # reintento de Meta: ya se atendió
    if config is None or not config.esta_activo():
        registro.respondido_con = 'ignorado'
    else:
        try:
            respuesta = motor.procesar(config, texto=texto, id_opcion=id_opcion)
        except Exception:  # el mensaje ya está guardado: Meta no reintentará, así que siempre se responde
            logger.exception('Asistente: fallo inesperado del motor (empresa %s).', canal.empresa_id)
            respuesta = motor.derivar(config, 'Ahora no puedo responder eso.')
        try:
            motor.enviar(obtener_adaptador(), canal, numero, respuesta)
            registro.respondido_con = {'menu': 'menu', 'guardada': 'guardada', 'ia': 'ia'}.get(
                respuesta.tipo, 'derivado')
        except Exception:
            logger.warning('Asistente: no se pudo responder (empresa %s).', canal.empresa_id)
            registro.respondido_con = 'derivado'
    registro.save(update_fields=['respondido_con'])


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def webhook_whatsapp(request):
    if not conf.asistente_activo():
        raise Http404
    if request.method == 'GET':
        return _suscripcion(request)

    cuerpo = request.body
    if not firma_valida(cuerpo, request.headers.get('X-Hub-Signature-256', '')):
        return HttpResponseForbidden()
    try:
        datos = json.loads(cuerpo)
        cambios = [_dict(c).get('value') for e in _dict(datos).get('entry') or [] for c in _dict(e).get('changes') or []]
    except (ValueError, AttributeError, TypeError):
        return HttpResponseBadRequest()

    for valor in cambios:
        if not isinstance(valor, dict):
            continue
        phone_number_id = str(_dict(valor.get('metadata')).get('phone_number_id') or '')
        canal = CanalWhatsApp.objects.filter(phone_number_id=phone_number_id, activo=True) \
            .select_related('empresa').first() if phone_number_id else None
        if canal is None:
            continue
        config = ConfigAsistente.objects.filter(empresa=canal.empresa).select_related('empresa').first()
        mensajes = valor.get('messages')
        for mensaje in mensajes if isinstance(mensajes, list) else []:
            if isinstance(mensaje, dict):
                _atender(canal, config, mensaje)
    return HttpResponse('ok')
