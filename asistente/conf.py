"""Configuración del asistente (Fase 2), leída del .env sin tocar settings.py.

Si `settings` define el nombre (por ejemplo con override_settings en pruebas), gana settings.
Todo viene apagado: sin estas variables el asistente no responde ni gasta nada.
"""
from decimal import Decimal

from decouple import config
from django.conf import settings

_SIN_VALOR = object()


def valor(nombre, default, cast=str):
    en_settings = getattr(settings, nombre, _SIN_VALOR)
    if en_settings is not _SIN_VALOR:
        return cast(en_settings) if cast is not bool else bool(en_settings)
    return config(nombre, default=default, cast=cast)


def asistente_activo():
    """Interruptor global: sin él no se atiende ninguna empresa ni se acepta el webhook."""
    return valor('ASISTENTE_ACTIVO', False, bool)


def app_secret():
    """App secret de Meta para verificar X-Hub-Signature-256."""
    return valor('WHATSAPP_APP_SECRET', '')


def verify_token():
    """Token que Meta repite al suscribir el webhook (hub.verify_token)."""
    return valor('WHATSAPP_VERIFY_TOKEN', '')


def proveedor_ia():
    """Ruta con puntos de la clase del proveedor de IA. Por defecto, desactivado (no llama a nadie)."""
    return valor('ASISTENTE_IA_PROVEEDOR', 'asistente.adaptadores.ia.IADesactivada')


def modelo_ia():
    return valor('ASISTENTE_IA_MODELO', 'gemini-flash-lite-latest')


def gemini_api_key():
    return valor('GEMINI_API_KEY', '')


def precio_entrada_mtok():
    """US$ por millón de tokens de entrada (Flash-Lite, verificado 2026-12-11)."""
    return Decimal(str(valor('IA_PRECIO_ENTRADA_MTOK', '0.25')))


def precio_salida_mtok():
    return Decimal(str(valor('IA_PRECIO_SALIDA_MTOK', '1.50')))
