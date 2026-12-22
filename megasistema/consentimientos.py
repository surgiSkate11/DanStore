"""Consentimientos del comprador de la plataforma (F6, LOPDP): una sola función por regla, las vistas solo la llaman.

Un consentimiento es específico (una finalidad), demostrable (versión y fecha) y revocable. Nunca se marca solo: lo
otorga la persona con una casilla vacía. El historial solo se agrega (ver `ConsentimientoComprador`). No guarda IP
(minimización): la prueba es la cuenta con correo verificado, la versión del texto y la fecha.
"""
from django.db import transaction
from django.utils import timezone

from .models import ConsentimientoComprador

# Se sube cuando cambia el texto de los términos o de la privacidad; cada consentimiento guarda la versión aceptada.
VERSION_TEXTOS = '2026-12-22'
FINALIDADES = [codigo for codigo, _ in ConsentimientoComprador.FINALIDADES]


def _vigentes(comprador, finalidad):
    return ConsentimientoComprador.objects.filter(comprador=comprador, finalidad=finalidad, revocado_en__isnull=True)


def vigente(comprador, finalidad):
    """True si el comprador tiene hoy ese consentimiento (otorgado y no revocado)."""
    return _vigentes(comprador, finalidad).exists()


def otorgar(comprador, finalidad):
    """Registra el consentimiento con la versión actual. Si ya estaba vigente no agrega otra fila."""
    if finalidad not in FINALIDADES:
        raise ValueError(f'Finalidad desconocida: {finalidad}')
    with transaction.atomic():
        existente = _vigentes(comprador, finalidad).first()
        if existente is not None:
            return existente
        return ConsentimientoComprador.objects.create(comprador=comprador, finalidad=finalidad, version=VERSION_TEXTOS)


def revocar(comprador, finalidad):
    """Marca como revocado el consentimiento vigente. Devuelve False si no había ninguno."""
    ahora = timezone.now()
    revocado = False
    with transaction.atomic():
        for fila in _vigentes(comprador, finalidad).select_for_update():
            fila.revocado_en = ahora
            fila.save(update_fields=['revocado_en'])
            revocado = True
    return revocado
