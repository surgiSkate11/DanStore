"""Mega sistema F5: ubicación del LOCAL del negocio (latitud y longitud de su `FichaMega`).

Es un dato público del negocio (el directorio lo publica para ordenar por cercanía en el navegador del comprador);
la ubicación del COMPRADOR no pasa nunca por aquí ni por el servidor.

- `leer(texto, limite, nombre)`: la única forma de convertir lo escrito en una coordenada válida (6 decimales).
- `guardar(empresa, latitud, longitud)`: único camino por el que el dueño escribe la ubicación; solo toca
  `latitud`, `longitud` y `actualizado_en`, nunca `activo` (que sigue siendo exclusivo de `activacion.cambiar`).
"""
import re
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from .activacion import _ficha_bloqueada

LATITUD_MAX = 90
LONGITUD_MAX = 180
MAX_CARACTERES = 32          # evita procesar textos enormes; una coordenada real mide menos de 14

MENSAJE_PAR = 'Escribe la latitud y la longitud, o déjalas vacías para quitar la ubicación.'
MENSAJE_SIMULTANEO = 'No pudimos guardar la ubicación porque hubo otro cambio al mismo tiempo. Inténtalo de nuevo.'

_NUMERO = re.compile(r'[+-]?[0-9]{1,3}(?:\.[0-9]+)?', re.ASCII)
_SEIS_DECIMALES = Decimal('0.000001')


def leer(texto, limite, nombre):
    """`Decimal` con 6 decimales, o None si `texto` está vacío. Lanza `ValidationError` en español si no sirve.

    Acepta coma o punto decimal y solo dígitos ASCII (nada de `1e2`, `nan`, `inf` ni dígitos de otros alfabetos).
    """
    texto = (texto or '').strip().replace(',', '.')
    if not texto:
        return None
    if len(texto) > MAX_CARACTERES or not _NUMERO.fullmatch(texto):
        raise ValidationError(f'La {nombre} no es un número válido.')
    valor = Decimal(texto)
    if abs(valor) > limite:
        raise ValidationError(f'La {nombre} debe estar entre -{limite} y {limite}.')
    return valor.quantize(_SEIS_DECIMALES, rounding=ROUND_HALF_UP) + Decimal(0)


def como_texto(valor):
    """Texto con punto decimal (nunca la coma de la configuración regional), o '' si no hay valor."""
    return '' if valor is None else format(valor, 'f')


def guardar(empresa, latitud, longitud):
    """Guarda (o quita, con `None` y `None`) la ubicación de `empresa` y de nadie más. Devuelve la ficha.

    Crea la ficha inactiva si no existía (crearla inactiva no es un cambio de estado). No toca `activo` ni
    agrega un `CambioMega`. Lanza `ValidationError` si falta uno de los dos valores o están fuera de rango.
    """
    if (latitud is None) != (longitud is None):
        raise ValidationError(MENSAJE_PAR)
    try:
        with transaction.atomic():
            ficha, _ = _ficha_bloqueada(empresa)
            if ficha is None:
                raise ValidationError(MENSAJE_SIMULTANEO)
            ficha.latitud, ficha.longitud = latitud, longitud
            ficha.clean_fields(exclude=[f.name for f in ficha._meta.fields if f.name not in ('latitud', 'longitud')])
            # Solo estas columnas: así `FichaMega.save` no ve ningún intento de tocar `activo`.
            ficha.save(update_fields=['latitud', 'longitud', 'actualizado_en'])
    except IntegrityError:
        raise ValidationError(MENSAJE_SIMULTANEO)
    return ficha
