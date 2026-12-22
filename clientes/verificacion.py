"""Verificación del correo de la cuenta de la tienda con un código de 6 dígitos (Referidos R0a, S6 y S8).

El código se guarda cifrado, vence en 30 minutos y se anula con 5 intentos fallidos. Un fallo del correo no lanza:
`enviar_codigo` devuelve 'fallo' y la página avisa. Todo se limita a la empresa de la cuenta.
"""
import secrets
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone

from empresas.correos import enviar_transaccional

from .models import CuentaCliente

MINUTOS_CODIGO = 30
MAX_INTENTOS = 5


def enviar_codigo(cuenta, email):
    """Guarda el correo y le manda un código. Devuelve 'enviado', 'duplicado', 'invalido' o 'fallo'."""
    email = (email or '').strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        return 'invalido'
    if CuentaCliente.objects.filter(empresa=cuenta.empresa, email__iexact=email).exclude(pk=cuenta.pk).exists():
        return 'duplicado'
    codigo = f'{secrets.randbelow(1_000_000):06d}'
    try:
        with transaction.atomic():
            actual = CuentaCliente.objects.select_for_update().get(pk=cuenta.pk, empresa=cuenta.empresa)
            if actual.email != email:
                actual.email = email
                actual.email_verificado_en = None
            actual.codigo_verificacion = codigo
            actual.codigo_verificacion_vence = timezone.now() + timedelta(minutes=MINUTOS_CODIGO)
            actual.intentos_verificacion = 0
            actual.save(update_fields=['email', 'email_verificado_en', 'codigo_verificacion',
                                       'codigo_verificacion_vence', 'intentos_verificacion'])
    except IntegrityError:  # otra cuenta de la tienda tomó ese correo en el mismo instante
        return 'duplicado'
    enviado = enviar_transaccional('verificacion_correo', email, {
        'nombre': actual.nombre, 'tienda': actual.empresa.nombre, 'codigo': codigo})
    return 'enviado' if enviado else 'fallo'


def _solo_digitos(texto):
    return ''.join(c for c in (texto or '') if c in '0123456789')


def verificar(cuenta, codigo):
    """True si el código es el vigente: el correo queda verificado. Cada fallo cuenta; 5 anulan el código."""
    with transaction.atomic():
        actual = CuentaCliente.objects.select_for_update().filter(pk=cuenta.pk, empresa=cuenta.empresa).first()
        ahora = timezone.now()
        if (actual is None or not actual.codigo_verificacion or actual.codigo_verificacion_vence is None
                or actual.codigo_verificacion_vence <= ahora or actual.intentos_verificacion >= MAX_INTENTOS):
            return False
        if not secrets.compare_digest(_solo_digitos(codigo).encode(), actual.codigo_verificacion.encode()):
            actual.intentos_verificacion += 1
            if actual.intentos_verificacion >= MAX_INTENTOS:
                actual.codigo_verificacion = ''
                actual.codigo_verificacion_vence = None
            actual.save(update_fields=['intentos_verificacion', 'codigo_verificacion', 'codigo_verificacion_vence'])
            return False
        actual.email_verificado_en = ahora
        actual.codigo_verificacion = ''
        actual.codigo_verificacion_vence = None
        actual.intentos_verificacion = 0
        actual.save(update_fields=['email_verificado_en', 'codigo_verificacion', 'codigo_verificacion_vence',
                                   'intentos_verificacion'])
        # Referidos R1b (S6): verificar la cuenta es un evento que cuenta; un fallo de referidos nunca lo deshace.
        from referidos.servicio import al_verificar_correo
        al_verificar_correo(actual)
        return True
