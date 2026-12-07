"""Validación del color de marca: exactamente `#RRGGBB` (6 dígitos hexadecimales)."""
import re

from django.core.exceptions import ValidationError

def mensaje_color_invalido(de_que):
    """Mensaje de la vista, p. ej. `mensaje_color_invalido('del fondo')`."""
    return f'El color {de_que} debe tener el formato #RRGGBB (por ejemplo #4338CA).'


MENSAJE_COLOR_INVALIDO = mensaje_color_invalido('de la marca')
# Mensaje del validador del modelo: no sabe de qué campo viene.
MENSAJE_COLOR_NEUTRO = 'El color debe tener el formato #RRGGBB (por ejemplo #4338CA).'

# \Z (no $) para que un salto de línea final no pase la validación.
_COLOR_HEX = re.compile(r'#[0-9A-Fa-f]{6}\Z')


def es_color_hex(valor):
    """True solo si `valor` es un texto `#RRGGBB`."""
    return isinstance(valor, str) and _COLOR_HEX.match(valor) is not None


def validar_color_hex(valor):
    if not es_color_hex(valor):
        raise ValidationError(MENSAJE_COLOR_NEUTRO, code='color_invalido')
