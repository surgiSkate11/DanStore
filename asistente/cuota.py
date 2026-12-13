"""Consumo de IA por empresa y límites (Fase 2).

Al llegar a un límite el asistente NO se queda callado: sigue con el menú y las respuestas
guardadas y ofrece pasar con una persona (ver motor.py). Solo deja de usar la IA.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from . import conf
from .models import ConsumoIA

MILLON = Decimal('1000000')


def costo_estimado(tokens_entrada, tokens_salida):
    costo = (Decimal(tokens_entrada) * conf.precio_entrada_mtok()
             + Decimal(tokens_salida) * conf.precio_salida_mtok()) / MILLON
    return costo.quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)


def registrar_consumo(empresa, *, proveedor, modelo, tokens_entrada, tokens_salida, duracion_ms, resultado):
    return ConsumoIA.objects.create(
        empresa=empresa, proveedor=proveedor, modelo=modelo, tokens_entrada=tokens_entrada,
        tokens_salida=tokens_salida, costo_usd=costo_estimado(tokens_entrada, tokens_salida),
        duracion_ms=duracion_ms, resultado=resultado,
    )


def _sumar(qs):
    datos = qs.aggregate(
        entrada=Coalesce(Sum('tokens_entrada'), 0), salida=Coalesce(Sum('tokens_salida'), 0),
        costo=Coalesce(Sum('costo_usd'), Decimal('0')),
    )
    return {'tokens': datos['entrada'] + datos['salida'], 'costo_usd': datos['costo']}


def _inicio_del_dia():
    return timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)


def consumo_hoy(empresa):
    return _sumar(ConsumoIA.objects.filter(empresa=empresa, creado_en__gte=_inicio_del_dia()))


def consumo_mes(empresa):
    inicio = _inicio_del_dia().replace(day=1)
    return _sumar(ConsumoIA.objects.filter(empresa=empresa, creado_en__gte=inicio))


def puede_usar_ia(config):
    """True solo si el dueño permite IA y la empresa está por debajo de los tres límites."""
    if not config.usar_ia:
        return False
    limites = config.limites()
    if not (limites['tokens_dia'] and limites['tokens_mes'] and limites['costo_mes_usd']):
        return False  # sin límites cargados no se gasta nada
    hoy = consumo_hoy(config.empresa)
    mes = consumo_mes(config.empresa)
    return (hoy['tokens'] < limites['tokens_dia']
            and mes['tokens'] < limites['tokens_mes']
            and mes['costo_usd'] < limites['costo_mes_usd'])
