"""Mega sistema F4: alertas de los negocios (plan §3.1). Se calculan al abrir la pantalla; no hay tareas programadas.

`abiertas()` es la única función de alertas: la usan la pantalla de alertas y la ficha de cada negocio. No guarda
nada: una alerta existe mientras el dato siga mal y desaparece sola al corregirlo.

- sin horario / sin productos / sin ubicación: las mismas reglas de `activacion` (lo que bloquea la activación).
- reclamos sin atender: reclamos abiertos hace más de `HORAS_RECLAMO_SIN_ATENDER` horas (valor inicial a validar).
"""
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Count
from django.utils import timezone

from empresas.models import Empresa
from ventas.models import ReclamoPedido

from . import activacion

HORAS_RECLAMO_SIN_ATENDER = 48

SIN_HORARIO = 'sin_horario'
SIN_PRODUCTOS = 'sin_productos'
SIN_UBICACION = 'sin_ubicacion'
RECLAMOS_SIN_ATENDER = 'reclamos_sin_atender'

TEXTOS = {
    SIN_HORARIO: 'Sin horario confirmado',
    SIN_PRODUCTOS: 'Sin productos disponibles con existencias',
    SIN_UBICACION: 'Sin ubicación en el mapa',
}


@dataclass(frozen=True)
class Alerta:
    codigo: str
    empresa_id: int
    empresa_nombre: str
    empresa_slug: str
    texto: str
    cantidad: int = 0


def _texto_reclamos(cantidad):
    return (f'{cantidad} reclamo{"s" if cantidad != 1 else ""} sin atender '
            f'hace más de {HORAS_RECLAMO_SIN_ATENDER} h')


def abiertas(empresas=None, ahora=None):
    """Alertas abiertas, ordenadas por negocio y por tipo.

    `empresas` es un queryset de `Empresa` (la ficha pasa solo la suya); sin él, todos los negocios activos
    (un negocio suspendido no genera alertas). Siempre 2 consultas, sin importar cuántos negocios haya.
    """
    ahora = ahora or timezone.now()
    if empresas is None:
        empresas = Empresa.objects.filter(activa=True)
    filas = list(activacion.con_faltantes(empresas).order_by('nombre', 'id')
                 .values('id', 'nombre', 'slug', 'tiene_horario', 'tiene_productos', 'tiene_ubicacion'))
    if not filas:
        return []
    limite = ahora - timedelta(hours=HORAS_RECLAMO_SIN_ATENDER)
    reclamos = dict(ReclamoPedido.objects
                    .filter(atendido=False, creado_en__lt=limite, venta__empresa_id__in=[f['id'] for f in filas])
                    .values_list('venta__empresa_id').annotate(n=Count('id')))
    alertas = []
    for fila in filas:
        base = (fila['id'], fila['nombre'], fila['slug'])
        for faltante in activacion.lista_de_faltantes(
                fila['tiene_horario'], fila['tiene_productos'], fila['tiene_ubicacion']):
            codigo = f"sin_{faltante['codigo']}"
            alertas.append(Alerta(codigo, *base, TEXTOS[codigo]))
        if reclamos.get(fila['id']):
            alertas.append(Alerta(RECLAMOS_SIN_ATENDER, *base, _texto_reclamos(reclamos[fila['id']]), reclamos[fila['id']]))
    return alertas
