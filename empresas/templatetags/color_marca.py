from django import template

from empresas.models import COLOR_MARCA_POR_DEFECTO
from empresas.validators import es_color_hex

register = template.Library()


@register.filter
def color_marca_seguro(valor):
    """El color guardado si es `#RRGGBB`; si no (datos viejos o vacío), el color por defecto.

    Se usa en todo lugar donde el color se imprime dentro de CSS, JS o atributos.
    """
    return valor if es_color_hex(valor) else COLOR_MARCA_POR_DEFECTO


@register.filter
def color_seguro(valor, defecto):
    """Como `color_marca_seguro`, pero con el color por defecto de cada campo (fondo, cabecera, texto)."""
    return valor if es_color_hex(valor) else defecto
