"""Datos de referidos para la ficha del cliente (R3, S11): quién lo refirió, a quién refirió, progreso y premios.

Siempre con la cuenta de la tienda de ESTA empresa: ni una cédula repetida en otra tienda mezcla datos.
"""
from cupones.models import Cupon
from empresas.modulos import empresa_tiene_modulo

from . import servicio
from .models import ProgramaReferidos, Referido

MAX_FILAS = 50


def _avance(nivel, contados):
    return contados % nivel.cantidad if nivel.repetible else min(contados, nivel.cantidad)


def _porcentaje(nivel, contados, ganados):
    if ganados and not nivel.repetible:
        return 100
    return _avance(nivel, contados) * 100 // nivel.cantidad


def _niveles(empresa, cuenta, programa):
    if programa is None:
        return []
    contados = servicio._contadores(programa, cuenta)
    prefijo = f'referido:{cuenta.pk}:'
    ganados = {}
    for origen_id in Cupon.objects.filter(empresa=empresa, origen='referido', origen_id__startswith=prefijo
                                          ).values_list('origen_id', flat=True):
        partes = origen_id.split(':')
        if len(partes) != 5 or not partes[3].isdigit():  # una huella con otra forma no rompe la ficha
            continue
        clave = (partes[2], int(partes[3]))
        ganados[clave] = ganados.get(clave, 0) + 1
    filas = []
    for nivel in programa.niveles.filter(activo=True).order_by('orden').prefetch_related('productos'):
        n, g = contados[nivel.evento], ganados.get((nivel.evento, nivel.cantidad), 0)
        filas.append({'nombre': nivel.nombre, 'evento': nivel.get_evento_display(), 'meta': nivel.cantidad,
                      'contados': n, 'ganados': g, 'repetible': nivel.repetible,
                      'porcentaje': _porcentaje(nivel, n, g),
                      # R2a (Mis referidos): avance hacia la meta, si ya se ganó alguna vez y cómo lo ve el cliente.
                      'avance': _avance(nivel, n), 'logrado': g > 0, 'vista_previa': nivel.vista_previa})
    return filas


def niveles_de_cuenta(empresa, cuenta, programa):
    """Progreso de la cuenta en cada nivel activo del programa (la ficha y «Mis referidos» comparten esto)."""
    return _niveles(empresa, cuenta, programa)


def datos_de_ficha(empresa, cuenta):
    """Lo que muestra la ficha, o None si la empresa no tiene el módulo de referidos."""
    if cuenta is None or cuenta.empresa_id != empresa.pk or not empresa_tiene_modulo(empresa, 'referidos'):
        return None
    programa = ProgramaReferidos.objects.filter(empresa=empresa).first()
    return {
        'programa': programa,
        'referido_por': Referido.objects.filter(empresa=empresa, referido=cuenta).select_related('referidor').first(),
        'hechos': list(Referido.objects.filter(empresa=empresa, referidor=cuenta).select_related('referido')
                       .order_by('-creado_en', '-id')[:MAX_FILAS]),
        'niveles': _niveles(empresa, cuenta, programa),
        'premios': list(Cupon.objects.filter(empresa=empresa, cuenta=cuenta, origen='referido')
                        .order_by('-creado_en', '-id')[:MAX_FILAS]),
    }
