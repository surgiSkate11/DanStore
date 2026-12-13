"""Adaptador de WhatsApp Cloud API (4.2.0): solo envío.

Reglas (RS-03): el token nunca sale en mensajes de error ni en registros. Por eso no se
registran cabeceras, las excepciones de `requests` no se encadenan (`from None`) y el texto
que devuelve Meta se limpia de cualquier aparición del token antes de usarlo.
"""
import logging

import requests
from django.conf import settings
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)

TIMEOUT_SEGUNDOS = 5  # por intento; el aviso completo tiene además un presupuesto de 15 s (avisos.py)
URL_BASE = 'https://graph.facebook.com'


class ErrorWhatsApp(Exception):
    """Fallo al enviar por WhatsApp. El mensaje está en español y nunca lleva el token."""


class ErrorTemporal(ErrorWhatsApp):
    """Vale la pena reintentar: tiempo agotado, sin conexión, HTTP 429 o 5xx."""


class ErrorPermanente(ErrorWhatsApp):
    """Reintentar no sirve: HTTP 4xx (400/401/403...), canal incompleto o respuesta inválida."""


class AdaptadorWhatsApp:
    """Interfaz común. Ambos métodos devuelven el id del mensaje o lanzan `ErrorWhatsApp`."""

    def enviar_texto(self, canal, numero, texto):
        raise NotImplementedError

    def enviar_plantilla(self, canal, numero, nombre, idioma, parametros):
        raise NotImplementedError

    def enviar_botones(self, canal, numero, texto, botones):
        """Hasta 3 botones de respuesta: `botones` = [(id, título de hasta 20 caracteres)]."""
        raise NotImplementedError

    def enviar_lista(self, canal, numero, texto, boton, filas):
        """Lista de hasta 10 filas: `filas` = [(id, título de hasta 24, descripción de hasta 72)]."""
        raise NotImplementedError


def _validar_botones(botones):
    if not 1 <= len(botones) <= 3 or any(not 1 <= len(titulo) <= 20 for _, titulo in botones):
        raise ErrorPermanente('WhatsApp admite de 1 a 3 botones con títulos de hasta 20 caracteres.')


def _validar_lista(boton, filas):
    if not 1 <= len(boton) <= 20:
        raise ErrorPermanente('El botón de la lista admite hasta 20 caracteres.')
    if not 1 <= len(filas) <= 10 or any(not 1 <= len(t) <= 24 or len(d or '') > 72 for _, t, d in filas):
        raise ErrorPermanente('WhatsApp admite de 1 a 10 filas con títulos de hasta 24 caracteres.')


def _validar_canal(canal):
    if canal is None:
        raise ErrorPermanente('No hay un canal de WhatsApp configurado para este negocio.')


class WhatsAppCloud(AdaptadorWhatsApp):
    """Envía con la WhatsApp Cloud API de Meta (requests, con tiempo límite)."""

    def enviar_texto(self, canal, numero, texto):
        return self._enviar(canal, {
            'messaging_product': 'whatsapp', 'to': numero, 'type': 'text',
            'text': {'body': texto},
        })

    def enviar_plantilla(self, canal, numero, nombre, idioma, parametros):
        return self._enviar(canal, {
            'messaging_product': 'whatsapp', 'to': numero, 'type': 'template',
            'template': {
                'name': nombre,
                'language': {'code': idioma},
                'components': [{
                    'type': 'body',
                    'parameters': [{'type': 'text', 'text': str(p)} for p in parametros],
                }],
            },
        })

    def enviar_botones(self, canal, numero, texto, botones):
        _validar_botones(botones)
        return self._enviar(canal, {
            'messaging_product': 'whatsapp', 'to': numero, 'type': 'interactive',
            'interactive': {
                'type': 'button', 'body': {'text': texto},
                'action': {'buttons': [{'type': 'reply', 'reply': {'id': i, 'title': t}} for i, t in botones]},
            },
        })

    def enviar_lista(self, canal, numero, texto, boton, filas):
        _validar_lista(boton, filas)
        return self._enviar(canal, {
            'messaging_product': 'whatsapp', 'to': numero, 'type': 'interactive',
            'interactive': {
                'type': 'list', 'body': {'text': texto},
                'action': {'button': boton, 'sections': [{'title': 'Opciones', 'rows': [
                    {'id': i, 'title': t, 'description': d or ''} for i, t, d in filas]}]},
            },
        })

    def _enviar(self, canal, cuerpo):
        _validar_canal(canal)
        token = canal.token
        if not token or not canal.phone_number_id:
            raise ErrorPermanente('El canal de WhatsApp está incompleto: falta el token o el ID del número.')
        url = f'{URL_BASE}/{settings.WHATSAPP_API_VERSION}/{canal.phone_number_id}/messages'
        try:
            resp = requests.post(
                url, headers={'Authorization': f'Bearer {token}'}, json=cuerpo, timeout=TIMEOUT_SEGUNDOS,
            )
        except requests.Timeout:
            logger.warning('WhatsApp: tiempo agotado (empresa %s).', canal.empresa_id)
            raise ErrorTemporal('WhatsApp no respondió a tiempo.') from None
        except requests.RequestException:
            logger.warning('WhatsApp: error de conexión (empresa %s).', canal.empresa_id)
            raise ErrorTemporal('No se pudo conectar con WhatsApp.') from None

        if 200 <= resp.status_code < 300:
            return self._id_mensaje(resp, canal)

        codigo, detalle = self._error_de_meta(resp, token)
        descripcion = f'HTTP {resp.status_code}'
        if codigo is not None:
            descripcion += f', código {codigo}'
        if detalle:
            descripcion += f': {detalle}'
        logger.warning('WhatsApp: envío fallido (empresa %s) %s.', canal.empresa_id, descripcion)
        if resp.status_code == 429 or resp.status_code >= 500:
            raise ErrorTemporal(f'WhatsApp no pudo procesar el envío por ahora ({descripcion}).')
        raise ErrorPermanente(f'WhatsApp rechazó el envío ({descripcion}).')

    @staticmethod
    def _id_mensaje(resp, canal):
        try:
            return resp.json()['messages'][0]['id']
        except (ValueError, KeyError, IndexError, TypeError):
            logger.warning('WhatsApp: respuesta sin id de mensaje (empresa %s).', canal.empresa_id)
            raise ErrorPermanente('WhatsApp respondió sin el id del mensaje.') from None

    @staticmethod
    def _error_de_meta(resp, token):
        """Código y mensaje del error de Meta, sin el token. Tolera cuerpos que no son JSON."""
        try:
            error = resp.json().get('error') or {}
            codigo = error.get('code')
            detalle = str(error.get('message') or '').replace(token, '***')
        except (ValueError, AttributeError, TypeError):
            return None, ''
        return codigo, detalle


class WhatsAppFalso(AdaptadorWhatsApp):
    """Adaptador de pruebas: no usa la red; guarda cada envío y puede fallar a pedido.

    El estado vive en la clase para que una prueba lo inspeccione aunque el código bajo
    prueba haya creado su propia instancia con `obtener_adaptador()`.
    """
    enviados = []
    intentos = 0
    _fallo = None
    _fallos_restantes = None

    @classmethod
    def reiniciar(cls):
        cls.enviados = []
        cls.intentos = 0
        cls._fallo = None
        cls._fallos_restantes = None

    @classmethod
    def fallar(cls, excepcion, veces=None):
        """Los próximos envíos lanzan `excepcion` (`veces` seguidas; sin `veces`, siempre)."""
        cls._fallo = excepcion
        cls._fallos_restantes = veces

    def enviar_texto(self, canal, numero, texto):
        return self._registrar(canal, numero, 'text', texto=texto)

    def enviar_plantilla(self, canal, numero, nombre, idioma, parametros):
        return self._registrar(
            canal, numero, 'template', plantilla=nombre, idioma=idioma, parametros=list(parametros),
        )

    def enviar_botones(self, canal, numero, texto, botones):
        _validar_botones(botones)
        return self._registrar(canal, numero, 'button', texto=texto, opciones=list(botones))

    def enviar_lista(self, canal, numero, texto, boton, filas):
        _validar_lista(boton, filas)
        return self._registrar(canal, numero, 'list', texto=texto, opciones=list(filas))

    def _registrar(self, canal, numero, tipo, texto=None, plantilla=None, idioma=None, parametros=None,
                   opciones=None):
        cls = WhatsAppFalso
        _validar_canal(canal)
        cls.intentos += 1
        if cls._fallo is not None:
            if cls._fallos_restantes is None:
                raise cls._fallo
            if cls._fallos_restantes > 0:
                cls._fallos_restantes -= 1
                raise cls._fallo
        id_mensaje = f'wamid.falso-{len(cls.enviados) + 1}'
        envio = {
            'empresa_id': canal.empresa_id, 'numero': numero, 'tipo': tipo, 'texto': texto,
            'plantilla': plantilla, 'idioma': idioma, 'parametros': parametros, 'id': id_mensaje,
        }
        if opciones is not None:
            envio['opciones'] = opciones
        cls.enviados.append(envio)
        return id_mensaje


def obtener_adaptador():
    """Instancia la clase de `settings.WHATSAPP_ADAPTADOR` (ruta con puntos)."""
    return import_string(settings.WHATSAPP_ADAPTADOR)()
