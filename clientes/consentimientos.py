"""Consentimientos de los clientes de la tienda (Tienda T4, S4, LOPDP).

Un consentimiento es específico (una finalidad), demostrable (versión, fecha e IP) y revocable. Nunca se marca
solo: lo otorga la persona con una casilla vacía por defecto. El historial solo se agrega (ver el modelo).
"""
from django.db import transaction
from django.utils import timezone

from .models import ConsentimientoCliente

# Se sube cuando cambia el texto de los términos o de la privacidad; cada consentimiento guarda la versión aceptada.
VERSION_TEXTOS = '2026-12-21'
FINALIDADES = [codigo for codigo, _ in ConsentimientoCliente.FINALIDAD_CHOICES]
# La casilla opcional de «promociones y sorteos» otorga y revoca estas dos finalidades juntas.
FINALIDADES_COMERCIALES = [ConsentimientoCliente.PROMOCIONES, ConsentimientoCliente.SORTEOS]


def _vigentes(cuenta, finalidad):
    return ConsentimientoCliente.objects.filter(cuenta=cuenta, empresa=cuenta.empresa_id, finalidad=finalidad,
                                                revocado_en__isnull=True)


def vigente(cuenta, finalidad):
    """True si la cuenta tiene hoy ese consentimiento (otorgado y no revocado)."""
    return _vigentes(cuenta, finalidad).exists()


def otorgar(cuenta, finalidad, ip=''):
    """Registra el consentimiento con la versión actual. Si ya estaba vigente no agrega otra fila."""
    if finalidad not in FINALIDADES:
        raise ValueError(f'Finalidad desconocida: {finalidad}')
    with transaction.atomic():
        existente = _vigentes(cuenta, finalidad).first()
        if existente is not None:
            return existente
        return ConsentimientoCliente.objects.create(cuenta=cuenta, empresa_id=cuenta.empresa_id, finalidad=finalidad,
                                                    version=VERSION_TEXTOS, ip=(ip or '')[:45])


def revocar(cuenta, finalidad):
    """Marca como revocado el consentimiento vigente. Devuelve False si no había ninguno."""
    ahora = timezone.now()
    revocado = False
    with transaction.atomic():
        for fila in _vigentes(cuenta, finalidad).select_for_update():
            fila.revocado_en = ahora
            fila.save(update_fields=['revocado_en'])
            revocado = True
    return revocado
