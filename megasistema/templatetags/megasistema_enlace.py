"""Etiqueta para el checkout de la tienda: la casilla «compartir con el negocio» del mega sistema (F7)."""
from django import template

from megasistema import enlace

register = template.Library()


@register.simple_tag(takes_context=True)
def casilla_enlace_negocio(context, empresa):
    """Dibuja el aviso y la casilla (sin marcar) si el comprador con sesión puede vincularse a `empresa`; si no, nada."""
    request = context.get('request')
    if request is None or empresa is None:
        return ''
    return enlace.casilla_html(request, empresa)
