"""Cierre de vínculos cuando desaparece la cuenta de un negocio (evidencia de consentimiento, LOPDP).

Borrar una `CuentaCliente` (sola, o junto con su `Empresa` por cascada) no borra el `VinculoComprador` ni su
consentimiento: las llaves quedan en NULL y aquí se deja constancia de cuándo terminó el vínculo. No toca promociones
(la cuenta se va) ni ningún dato del negocio.
"""
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone

from clientes.models import CuentaCliente

from . import consentimientos
from .models import ConsentimientoComprador, VinculoComprador


@receiver(pre_delete, sender=CuentaCliente, dispatch_uid='megasistema.cerrar_vinculo_de_cuenta_borrada')
def cerrar_vinculo_de_cuenta_borrada(sender, instance, **kwargs):
    ahora = timezone.now()
    for vinculo in VinculoComprador.objects.select_related('comprador').filter(cuenta_id=instance.pk,
                                                                              revocado_en__isnull=True):
        vinculo.revocado_en = ahora
        vinculo.save(update_fields=['revocado_en'])
        consentimientos.revocar(vinculo.comprador, ConsentimientoComprador.ENLACE_NEGOCIO, vinculo=vinculo)
