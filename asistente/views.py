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
from .adaptadores.whatsapp import ErrorWhatsApp, obtener_adaptador
from .models import CanalWhatsApp, ConfigAsistente, MensajeRecibido

logger = logging.getLogger(__name__)


def firma_valida(cuerpo, firma):
    secreto = conf.app_secret()
    if not secreto or not firma or not firma.startswith('sha256='):
        return False
    esperada = 'sha256=' + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperada, firma)


def _suscripcion(request):
    esperado = conf.verify_token()
    recibido = request.GET.get('hub.verify_token', '')
    if (request.GET.get('hub.mode') == 'subscribe' and esperado
            and hmac.compare_digest(esperado.encode(), recibido.encode())):
        return HttpResponse(request.GET.get('hub.challenge', ''), content_type='text/plain')
    return HttpResponseForbidden()


def _contenido(mensaje):
    """(texto, id_opcion) de un mensaje de texto o de una respuesta a botón/lista."""
    if mensaje.get('type') == 'text':
        return (mensaje.get('text') or {}).get('body', ''), None
    if mensaje.get('type') == 'interactive':
        interactivo = mensaje.get('interactive') or {}
        respuesta = interactivo.get('button_reply') or interactivo.get('list_reply') or {}
        return respuesta.get('title', ''), str(respuesta.get('id', '')) or None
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
        respuesta = motor.procesar(config, texto=texto, id_opcion=id_opcion)
        try:
            motor.enviar(obtener_adaptador(), canal, numero, respuesta)
            registro.respondido_con = {'menu': 'menu', 'guardada': 'guardada', 'ia': 'ia'}.get(
                respuesta.tipo, 'derivado')
        except ErrorWhatsApp:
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
        cambios = [c.get('value') or {} for e in datos.get('entry') or [] for c in e.get('changes') or []]
    except (ValueError, AttributeError, TypeError):
        return HttpResponseBadRequest()

    for valor in cambios:
        if not isinstance(valor, dict):
            continue
        phone_number_id = str((valor.get('metadata') or {}).get('phone_number_id') or '')
        canal = CanalWhatsApp.objects.filter(phone_number_id=phone_number_id, activo=True) \
            .select_related('empresa').first() if phone_number_id else None
        if canal is None:
            continue
        config = ConfigAsistente.objects.filter(empresa=canal.empresa).select_related('empresa').first()
        for mensaje in valor.get('messages') or []:
            if isinstance(mensaje, dict):
                _atender(canal, config, mensaje)
    return HttpResponse('ok')
