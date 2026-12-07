"""Registro de seguridad (RS-14): logins fallidos en el logger 'seguridad'."""
import hashlib
import logging

from django.contrib.auth.signals import user_login_failed
from django.dispatch import receiver

from tiendita_project.utils import obtener_ip_cliente

logger_seguridad = logging.getLogger('seguridad')


def huella_usuario(texto):
    """Identificador no reversible del usuario o correo escrito (LOPDP: no va en claro)."""
    return hashlib.sha256(str(texto).strip().lower().encode()).hexdigest()[:12]


@receiver(user_login_failed, dispatch_uid='usuarios.registrar_login_fallido')
def registrar_login_fallido(sender, credentials, request=None, **kwargs):
    # Nunca se lee credentials['password']. Misma IP que usa el límite de intentos.
    logger_seguridad.warning(
        'Login fallido: usuario=%s ip=%r',
        huella_usuario(credentials.get('username', '')),
        obtener_ip_cliente(request) if request is not None else '',
    )
