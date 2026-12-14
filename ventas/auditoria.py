"""Registro de auditoría de las operaciones críticas de facturación (Lote 3c, S4)."""
from .models import RegistroAuditoria


def auditar(empresa, usuario, accion, objeto, descripcion, datos=None):
    """Deja constancia de una operación. Llamarlo DENTRO de la transacción de la operación.

    `datos` lleva solo valores de negocio (montos, estados, cantidades), nunca secretos ni datos
    personales completos del cliente.
    """
    if usuario is not None and not getattr(usuario, 'is_authenticated', False):
        usuario = None
    return RegistroAuditoria.objects.create(
        empresa=empresa,
        usuario=usuario,
        accion=accion,
        modelo=objeto._meta.model_name,
        objeto_id=objeto.pk,
        descripcion=descripcion[:255],
        datos=datos or {},
    )
