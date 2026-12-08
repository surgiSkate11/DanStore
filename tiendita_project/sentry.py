"""Sentry (RS-14): avisa de errores y de eventos de seguridad sin enviar datos personales.

Sin SENTRY_DSN no se inicializa nada: la app funciona igual en local, pruebas y CI.
"""
import logging
import re
from urllib.parse import parse_qsl, urlencode

FILTRADO = '[Filtrado]'

# Fragmentos que, dentro del nombre de una clave, la marcan como sensible.
_FRAGMENTOS = (
    'password', 'passwd', 'token', 'secret', 'cookie', 'authorization', 'csrf',
    'api_key', 'apikey', 'session', 'cedula', 'telefono', 'email', 'correo',
)
# "ruc" como fragmento marcaría "construction": solo cuenta como palabra suelta.
_PALABRAS = {'ruc'}


def _es_sensible(clave):
    if not isinstance(clave, str):
        return False
    minuscula = clave.lower()
    if any(f in minuscula for f in _FRAGMENTOS):
        return True
    return bool(_PALABRAS.intersection(re.split(r'[^a-z0-9]+', minuscula)))


def _limpiar(valor):
    if isinstance(valor, dict):
        return {k: FILTRADO if _es_sensible(k) else _limpiar(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_limpiar(v) for v in valor]
    return valor


def _limpiar_query_string(query):
    if not isinstance(query, str):
        return _limpiar(query)
    pares = [(k, FILTRADO if _es_sensible(k) else v) for k, v in parse_qsl(query, keep_blank_values=True)]
    return urlencode(pares)


def limpiar_evento(event, hint):
    """`before_send`: quita contraseñas, tokens, cookies, cabeceras y datos personales."""
    evento = _limpiar(event)
    peticion = evento.get('request') if isinstance(evento, dict) else None
    if isinstance(peticion, dict) and 'query_string' in peticion:
        peticion['query_string'] = _limpiar_query_string(event['request']['query_string'])
    return evento


def _es_de_sentry(handler):
    return type(handler).__name__ == 'EventHandler'


def _quitar_handler_seguridad():
    logger = logging.getLogger('seguridad')
    for handler in [h for h in logger.handlers if _es_de_sentry(h)]:
        logger.removeHandler(handler)


def configurar_sentry(dsn, environment='production', traces_sample_rate=0.0):
    """Inicializa Sentry si hay DSN. Devuelve True si lo inicializó."""
    if not dsn or not dsn.strip():
        return False

    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import EventHandler, LoggingIntegration

    sentry_sdk.init(
        dsn=dsn.strip(),
        integrations=[
            DjangoIntegration(),
            # Globalmente solo los ERROR: django.request avisa cada 404 como WARNING.
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR),
        ],
        send_default_pii=False,
        environment=environment,
        traces_sample_rate=traces_sample_rate,
        before_send=limpiar_evento,
    )

    # Logins fallidos y rutas trampa (logger 'seguridad') llegan desde WARNING.
    _quitar_handler_seguridad()
    logging.getLogger('seguridad').addHandler(EventHandler(level=logging.WARNING))
    return True
