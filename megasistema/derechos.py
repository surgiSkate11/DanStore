"""Derechos del comprador sobre su cuenta global (F8, LOPDP): descargar sus datos y eliminar la cuenta.

- `datos_del_comprador(comprador)`: SOLO los datos del propio comprador, listos para un JSON. Sin contraseña, sin
  códigos, sin identificadores internos ni tokens, y los pedidos solo de negocios vinculados y no revocados.
- `eliminar_cuenta(comprador)`: anonimiza la fila (no la borra: el historial de consentimientos la protege), retira las
  promociones de sus negocios vinculados, revoca vínculos y consentimientos y NO toca las ventas ni las `CuentaCliente` de los negocios (son del negocio).

Nada de aquí lee ni escribe `clientes.Cliente`.
"""
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone

from ventas.pedidos import estado_para_cliente

from . import consentimientos, enlace
from .models import Comprador, ConsentimientoComprador, VinculoComprador

DOMINIO_ANONIMO = 'cuenta-eliminada.invalid'  # `.invalid` está reservado: nunca es un correo real
NOMBRE_ANONIMO = 'Cuenta eliminada'
FORMATO_DE_LA_DESCARGA = 1


def datos_del_comprador(comprador):
    """Diccionario con lo que la plataforma guarda de este comprador (derecho de acceso y portabilidad)."""
    vinculos = (VinculoComprador.objects.select_related('empresa').filter(comprador=comprador)
                .order_by('creado_en', 'id'))
    consentimientos_propios = (ConsentimientoComprador.objects.select_related('vinculo__empresa')
                               .filter(comprador=comprador).order_by('otorgado_en', 'id'))
    return {
        'formato': FORMATO_DE_LA_DESCARGA,
        'generado_en': timezone.now().isoformat(),
        'perfil': {
            'nombre': comprador.nombre, 'correo': comprador.email, 'telefono': comprador.telefono,
            'creado_en': comprador.creado_en, 'correo_verificado_en': comprador.verificado_en,
            'ultimo_ingreso': comprador.ultimo_ingreso,
        },
        'consentimientos': [{
            'finalidad': c.finalidad, 'version': c.version,
            'negocio': c.vinculo.empresa.nombre if c.vinculo_id else None,
            'otorgado_en': c.otorgado_en, 'revocado_en': c.revocado_en,
        } for c in consentimientos_propios],
        'vinculos': [{'negocio': v.empresa.nombre, 'creado_en': v.creado_en, 'revocado_en': v.revocado_en}
                     for v in vinculos],
        'pedidos': [{
            'negocio': p.empresa.nombre, 'numero': p.numero_factura, 'fecha': p.fecha, 'total': p.total,
            'estado': estado_para_cliente(p),
        } for p in enlace.pedidos_del_comprador(comprador)],
    }


def eliminar_cuenta(comprador):
    """Elimina la cuenta global: revoca vínculos y consentimientos y anonimiza el perfil. Todo en una transacción.

    Devuelve False (sin escribir nada) si la cuenta ya estaba eliminada. El correo original queda libre: puede
    registrarse otra vez como una cuenta nueva. Las ventas y las cuentas de los negocios no se tocan.
    """
    with transaction.atomic():
        actual = Comprador.objects.select_for_update().filter(pk=comprador.pk, eliminado_en__isnull=True).first()
        if actual is None:
            return False
        # `enlace.revocar` retira primero las promociones y sorteos de cada negocio vinculado vigente y luego el vínculo.
        for vinculo in VinculoComprador.objects.select_for_update().filter(comprador=actual, revocado_en__isnull=True):
            enlace.revocar(actual, vinculo)
        consentimientos.revocar(actual, ConsentimientoComprador.TERMINOS_PLATAFORMA)
        actual.email = f'eliminado-{actual.pk}@{DOMINIO_ANONIMO}'  # único por comprador
        actual.nombre = f'{NOMBRE_ANONIMO} {actual.pk}'
        actual.telefono = ''
        actual.password = make_password(None)  # contraseña inutilizable
        actual.activo = False
        actual.verificado_en = None
        actual.ultimo_ingreso = None
        actual.codigo_hash, actual.codigo_vence, actual.intentos_codigo = '', None, 0
        actual.eliminado_en = timezone.now()
        actual.save(update_fields=['email', 'nombre', 'telefono', 'password', 'activo', 'verificado_en',
                                   'ultimo_ingreso', 'codigo_hash', 'codigo_vence', 'intentos_codigo',
                                   'eliminado_en'])
    return True
