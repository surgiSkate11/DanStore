"""Reglas de las reseñas (P3, S1): quién puede reseñar, cómo se crea y el resumen público.

Las vistas solo llaman aquí; así la regla es una sola y se prueba por la interfaz pública.
"""
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count

from .models import ESTRELLAS_MAX, ESTRELLAS_MIN, Resena

ESTADO_RECIBIDO = 'completada'  # «completada» equivale a «entregado» (ventas.models.Venta.ESTADO_CHOICES)

MENSAJE_NO_RECIBIDO = 'Solo puedes reseñar un pedido que ya recibiste.'
MENSAJE_YA_RESENADA = 'Este pedido ya tiene tu reseña.'
MENSAJE_ESTRELLAS = f'Elige entre {ESTRELLAS_MIN} y {ESTRELLAS_MAX} estrellas.'


class ResenaRechazada(Exception):
    """La reseña no cumple las reglas; el mensaje está listo para mostrarse al cliente."""


def motivo_para_no_resenar(cuenta, venta):
    """None si `cuenta` puede reseñar `venta`; si no, el motivo en español. Es una pregunta, no cambia nada."""
    if venta.empresa_id != cuenta.empresa_id or venta.cuenta_cliente_id != cuenta.pk:
        return MENSAJE_NO_RECIBIDO
    if venta.estado != ESTADO_RECIBIDO:
        return MENSAJE_NO_RECIBIDO
    if Resena.objects.filter(venta_id=venta.pk).exists():
        return MENSAJE_YA_RESENADA
    return None


def crear_resena(cuenta, venta, estrellas, comentario=''):
    """Crea la reseña de `venta` en nombre de `cuenta` o lanza `ResenaRechazada` sin tocar nada."""
    motivo = motivo_para_no_resenar(cuenta, venta)
    if motivo:
        raise ResenaRechazada(motivo)
    try:
        with transaction.atomic():
            return Resena.objects.create(empresa=venta.empresa, cuenta=cuenta, venta=venta,
                                         estrellas=estrellas, comentario=comentario)
    except IntegrityError:  # dos envíos a la vez: gana el primero
        raise ResenaRechazada(MENSAJE_YA_RESENADA)


def visibles(empresa):
    """Reseñas publicadas de UNA empresa (nunca las ocultas ni las de otra)."""
    return Resena.objects.filter(empresa=empresa, visible=True)


def resumen(empresa):
    """{'promedio': float | None, 'cantidad': int} de las reseñas visibles de la empresa."""
    datos = visibles(empresa).aggregate(promedio=Avg('estrellas'), cantidad=Count('id'))
    promedio = datos['promedio']
    return {'promedio': float(promedio) if promedio is not None else None, 'cantidad': datos['cantidad']}
