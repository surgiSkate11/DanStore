"""Reseñas en la tienda pública: `tienda_publica` vive en `dashboard` y no se toca (S4), así que la plantilla
pide aquí lo que necesita: `{% resenas_de_la_tienda empresa as opiniones %}`."""
from django import template

from resenas.models import ESTRELLAS_MAX
from resenas.servicio import resumen, visibles

register = template.Library()

RECIENTES = 12


@register.simple_tag
def resenas_de_la_tienda(empresa, limite=RECIENTES):
    """Promedio, cantidad y las últimas reseñas VISIBLES de `empresa` (nunca ocultas ni de otra empresa)."""
    datos = resumen(empresa)
    datos['recientes'] = list(visibles(empresa).select_related('cuenta')[:limite]) if datos['cantidad'] else []
    datos['rango'] = range(1, ESTRELLAS_MAX + 1)
    datos['promedio_entero'] = int(datos['promedio'] + 0.5) if datos['promedio'] is not None else 0
    return datos
