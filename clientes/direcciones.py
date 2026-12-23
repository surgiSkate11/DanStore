"""Direcciones de entrega guardadas de las cuentas de la tienda online (P2 T1: S2).

Todo se hace desde la cuenta: una dirección nunca se busca solo por su id. Cada cuenta tiene una sola
predeterminada (lo garantiza también una restricción en la base de datos).
"""
from django.db import transaction

from .models import CuentaCliente, DireccionEntrega

MENSAJE_MAXIMO = (f'Ya guardaste el máximo de {DireccionEntrega.MAXIMO_POR_CUENTA} direcciones. '
                  'Borra una para agregar otra.')


class MaximoDirecciones(Exception):
    """La cuenta ya tiene el máximo de direcciones. `mensaje` está listo para mostrarse."""
    mensaje = MENSAJE_MAXIMO


def direccion_de_la_cuenta(cuenta, direccion_id):
    """La dirección de ESTA cuenta con ese id, o None (la de otro cliente o de otra tienda no existe para ella)."""
    return cuenta.direcciones.select_related('cuenta', 'zona').filter(pk=direccion_id).first()


def _bloquear(cuenta):
    """Serializa los cambios de direcciones de una misma cuenta (límite y predeterminada)."""
    CuentaCliente.objects.select_for_update().filter(pk=cuenta.pk).first()


@transaction.atomic
def crear_direccion(cuenta, alias, direccion, zona, referencia, predeterminada=False, latitud=None, longitud=None):
    _bloquear(cuenta)
    guardadas = cuenta.direcciones.count()
    if guardadas >= DireccionEntrega.MAXIMO_POR_CUENTA:
        raise MaximoDirecciones()
    nueva = DireccionEntrega(cuenta=cuenta, alias=alias, direccion=direccion, zona=zona, referencia=referencia,
                             latitud=latitud, longitud=longitud)
    if predeterminada or guardadas == 0:
        cuenta.direcciones.filter(predeterminada=True).update(predeterminada=False)
        nueva.predeterminada = True
    nueva.save()
    return nueva


@transaction.atomic
def editar_direccion(direccion, alias, texto, zona, referencia, predeterminada=False, latitud=None, longitud=None):
    """Cambia los datos. Marcarla como predeterminada se respeta; desmarcarla no deja a la cuenta sin una."""
    _bloquear(direccion.cuenta)
    direccion.alias, direccion.direccion, direccion.zona, direccion.referencia = alias, texto, zona, referencia
    direccion.latitud, direccion.longitud = latitud, longitud
    if predeterminada and not direccion.predeterminada:
        direccion.cuenta.direcciones.filter(predeterminada=True).update(predeterminada=False)
        direccion.predeterminada = True
    direccion.save()
    return direccion


@transaction.atomic
def marcar_predeterminada(direccion):
    _bloquear(direccion.cuenta)
    direccion.cuenta.direcciones.filter(predeterminada=True).exclude(pk=direccion.pk).update(predeterminada=False)
    if not direccion.predeterminada:
        direccion.predeterminada = True
        direccion.save(update_fields=['predeterminada', 'actualizado_en'])
    return direccion


@transaction.atomic
def eliminar_direccion(direccion):
    """Borra la dirección; si era la predeterminada, la marca pasa a otra de la misma cuenta (si queda alguna)."""
    cuenta = direccion.cuenta
    _bloquear(cuenta)
    era_predeterminada = direccion.predeterminada
    direccion.delete()
    if era_predeterminada:
        otra = cuenta.direcciones.order_by('alias', 'id').first()
        if otra is not None:
            otra.predeterminada = True
            otra.save(update_fields=['predeterminada', 'actualizado_en'])
