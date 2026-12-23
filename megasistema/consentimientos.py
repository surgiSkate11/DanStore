"""Consentimientos del comprador de la plataforma (F6, LOPDP): una sola función por regla, las vistas solo la llaman.

Un consentimiento es específico (una finalidad), demostrable (versión y fecha) y revocable. Nunca se marca solo: lo
otorga la persona con una casilla vacía. El historial solo se agrega (ver `ConsentimientoComprador`). No guarda IP
(minimización): la prueba es la cuenta con correo verificado, la versión del texto y la fecha.
"""
from django.db import transaction
from django.utils import timezone

from .models import ConsentimientoComprador

# Se sube cuando cambia el texto de los términos o de la privacidad; cada consentimiento guarda la versión aceptada.
VERSION_TEXTOS = '2026-12-23'
FINALIDADES = [codigo for codigo, _ in ConsentimientoComprador.FINALIDADES]


def _vigentes(comprador, finalidad, vinculo=None):
    return ConsentimientoComprador.objects.filter(comprador=comprador, finalidad=finalidad, vinculo=vinculo,
                                                  revocado_en__isnull=True)


def _validar(comprador, finalidad, vinculo):
    if finalidad not in FINALIDADES:
        raise ValueError(f'Finalidad desconocida: {finalidad}')
    # `enlace_negocio` es por negocio: siempre con el vínculo (del mismo comprador); los demás, nunca.
    if (finalidad == ConsentimientoComprador.ENLACE_NEGOCIO) != (vinculo is not None):
        raise ValueError('El consentimiento de enlace lleva su vínculo; los demás no.')
    if vinculo is not None and vinculo.comprador_id != comprador.pk:
        raise ValueError('El vínculo no es de este comprador.')


def vigente(comprador, finalidad, vinculo=None):
    """True si el comprador tiene hoy ese consentimiento (otorgado y no revocado). El de enlace, por vínculo."""
    return _vigentes(comprador, finalidad, vinculo).exists()


def otorgar(comprador, finalidad, vinculo=None, version=None):
    """Registra el consentimiento con la versión indicada (por defecto, la actual). Si ya estaba vigente no agrega otra."""
    _validar(comprador, finalidad, vinculo)
    with transaction.atomic():
        existente = _vigentes(comprador, finalidad, vinculo).first()
        if existente is not None:
            return existente
        return ConsentimientoComprador.objects.create(comprador=comprador, finalidad=finalidad, vinculo=vinculo,
                                                      version=version or VERSION_TEXTOS)


def revocar(comprador, finalidad, vinculo=None):
    """Marca como revocado el consentimiento vigente. Devuelve False si no había ninguno."""
    ahora = timezone.now()
    revocado = False
    with transaction.atomic():
        for fila in _vigentes(comprador, finalidad, vinculo).select_for_update():
            fila.revocado_en = ahora
            fila.save(update_fields=['revocado_en'])
            revocado = True
    return revocado
