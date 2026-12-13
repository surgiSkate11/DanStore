"""Proveedores de IA intercambiables (Fase 2).

El resto del sistema solo conoce `ProveedorIA.generar(...)` y `RespuestaIA`. Para cambiar de
proveedor se escribe otra clase y se apunta `ASISTENTE_IA_PROVEEDOR` a ella; nada más cambia.

Por defecto el proveedor es `IADesactivada`: no llama a nadie ni gasta nada (S1).
Regla: la clave nunca sale en errores ni registros (va en cabecera y se limpia de los mensajes).
"""
import json
import logging
from dataclasses import dataclass

import requests
from django.utils.module_loading import import_string

from .. import conf

logger = logging.getLogger(__name__)

TIMEOUT_SEGUNDOS = 8
MAX_TOKENS_SALIDA = 400


class ErrorIA(Exception):
    """Fallo del proveedor de IA. Mensaje en español, sin la clave."""


@dataclass
class RespuestaIA:
    texto: str
    tokens_entrada: int
    tokens_salida: int
    modelo: str
    datos: dict | None = None


class ProveedorIA:
    nombre = 'base'

    def generar(self, sistema, mensaje, esquema=None):
        """`sistema`: instrucciones y datos de la empresa. `esquema`: JSON Schema si se pide JSON."""
        raise NotImplementedError


class IADesactivada(ProveedorIA):
    nombre = 'desactivada'

    def generar(self, sistema, mensaje, esquema=None):
        raise ErrorIA('El proveedor de IA no está activado.')


class IAFalsa(ProveedorIA):
    """Para pruebas: devuelve `respuesta` (o lanza `fallo`) y guarda las llamadas en la clase."""
    nombre = 'falsa'
    llamadas = []
    respuesta = RespuestaIA(texto='Respuesta de prueba.', tokens_entrada=100, tokens_salida=20, modelo='falso')
    fallo = None

    @classmethod
    def reiniciar(cls):
        cls.llamadas = []
        cls.respuesta = RespuestaIA(texto='Respuesta de prueba.', tokens_entrada=100, tokens_salida=20,
                                    modelo='falso')
        cls.fallo = None

    def generar(self, sistema, mensaje, esquema=None):
        IAFalsa.llamadas.append({'sistema': sistema, 'mensaje': mensaje, 'esquema': esquema})
        if IAFalsa.fallo is not None:
            raise IAFalsa.fallo
        return IAFalsa.respuesta


class GeminiAPI(ProveedorIA):
    """Google Gemini (REST generateContent). Listo para usar; se activa solo con la configuración."""
    nombre = 'gemini'
    URL = 'https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent'

    def generar(self, sistema, mensaje, esquema=None):
        clave, modelo = conf.gemini_api_key(), conf.modelo_ia()
        if not clave:
            raise ErrorIA('Falta la clave del proveedor de IA.')
        generacion = {'maxOutputTokens': MAX_TOKENS_SALIDA, 'temperature': 0.2}
        if esquema is not None:
            generacion.update(responseMimeType='application/json', responseSchema=esquema)
        cuerpo = {
            'systemInstruction': {'parts': [{'text': sistema}]},
            'contents': [{'role': 'user', 'parts': [{'text': mensaje}]}],
            'generationConfig': generacion,
        }
        try:
            resp = requests.post(self.URL.format(modelo=modelo), headers={'x-goog-api-key': clave},
                                 json=cuerpo, timeout=TIMEOUT_SEGUNDOS)
        except requests.Timeout:
            raise ErrorIA('El proveedor de IA no respondió a tiempo.') from None
        except requests.RequestException:
            raise ErrorIA('No se pudo conectar con el proveedor de IA.') from None

        if not 200 <= resp.status_code < 300:
            try:
                detalle = str((resp.json().get('error') or {}).get('message') or '')
            except (ValueError, AttributeError, TypeError):
                detalle = ''
            detalle = detalle.replace(clave, '***')
            logger.warning('IA: HTTP %s: %s', resp.status_code, detalle)  # detalle sin la clave
            raise ErrorIA(f'El proveedor de IA rechazó la solicitud (HTTP {resp.status_code}).')

        try:
            datos = resp.json()
            texto = datos['candidates'][0]['content']['parts'][0]['text']
            uso = datos.get('usageMetadata') or {}
            respuesta = RespuestaIA(texto=str(texto), tokens_entrada=int(uso.get('promptTokenCount') or 0),
                                    tokens_salida=int(uso.get('candidatesTokenCount') or 0), modelo=modelo)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ErrorIA('El proveedor de IA devolvió una respuesta inesperada.') from None
        if esquema is not None:
            try:
                respuesta.datos = json.loads(texto)
            except ValueError:
                raise ErrorIA('El proveedor de IA no devolvió JSON válido.') from None
        return respuesta


def obtener_proveedor():
    return import_string(conf.proveedor_ia())()
