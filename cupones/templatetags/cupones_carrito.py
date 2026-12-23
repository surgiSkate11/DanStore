"""Etiqueta para el checkout de la tienda: los cupones de premio que el cliente con sesión puede aplicar (R2b, S9)."""
from django import template

from cupones import servicio

register = template.Library()


@register.simple_tag
def cupones_para_carrito(empresa, cuenta):
    """Cupones disponibles (sin vencer) de ESTA cuenta en ESTA tienda; vacío para un invitado."""
    if empresa is None or cuenta is None:
        return []
    return list(servicio.disponibles_de(empresa, cuenta))
