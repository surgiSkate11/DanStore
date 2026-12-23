"""Código de 6 dígitos al correo del comprador (F6). Servicio propio del mega sistema.

Por qué no se reutiliza `clientes.verificacion` tal cual: sus funciones reciben una `CuentaCliente`, guardan el
código en campos de esa cuenta, buscan por `empresa` y al verificar avisan a `referidos`. El comprador es global
(sin empresa) y no debe tocar cuentas de negocio. Lo que sí se reutiliza, sin copiarlo:
- `empresas.correos.enviar_transaccional` (plantilla `verificacion_correo`, editable por el superadmin; nunca lanza).
- Los límites de `clientes.verificacion` (30 minutos y 5 intentos), para que ambos flujos den las mismas garantías.

Garantías: el código es de un solo uso, vence, se anula con 5 fallos y se guarda con hash (HMAC con la clave del
servidor y el id del comprador), nunca en claro. Un fallo del correo no lanza: `enviar_codigo` devuelve 'fallo'.
"""
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from clientes.verificacion import MAX_INTENTOS, MINUTOS_CODIGO
from empresas.correos import enviar_transaccional

from . import consentimientos
from .models import Comprador, ConsentimientoComprador

NOMBRE_PLATAFORMA = 'DanStore'
SALUDO_GENERICO = 'comprador'  # «Hola comprador:» en la plantilla `verificacion_correo`


def _hash(comprador_id, codigo):
    return salted_hmac('megasistema.codigo_comprador', f'{comprador_id}:{codigo}', algorithm='sha256').hexdigest()


def _solo_digitos(texto):
    return ''.join(c for c in (texto or '') if c in '0123456789')


def enviar_codigo(comprador):
    """Genera un código nuevo (anula el anterior) y lo manda al correo. Devuelve 'enviado' o 'fallo'.

    El saludo es genérico: el correo aún no está verificado, así que el nombre que escribió quien se registra no se
    usa (podría usarse para suplantar a alguien en el mensaje que le llega a un tercero).
    """
    codigo = f'{secrets.randbelow(1_000_000):06d}'
    with transaction.atomic():
        actual = Comprador.objects.select_for_update().filter(
            pk=comprador.pk, verificado_en__isnull=True, eliminado_en__isnull=True).first()
        if actual is None:
            return 'fallo'
        actual.codigo_hash = _hash(actual.pk, codigo)
        actual.codigo_vence = timezone.now() + timedelta(minutes=MINUTOS_CODIGO)
        actual.intentos_codigo = 0
        actual.save(update_fields=['codigo_hash', 'codigo_vence', 'intentos_codigo'])
    enviado = enviar_transaccional('verificacion_correo', actual.email, {
        'nombre': SALUDO_GENERICO, 'tienda': NOMBRE_PLATAFORMA, 'codigo': codigo})
    return 'enviado' if enviado else 'fallo'


def verificar(email, codigo, perfil):
    """El `Comprador` activado si `codigo` es el vigente de la cuenta pendiente de `email`; si no, None.

    `perfil` es lo que dejó el navegador que verifica (`compradores.registro_en_curso`): nombre, teléfono, contraseña
    en hash y versión de los términos que aceptó. Se guardan AHORA, junto con el consentimiento, en la misma
    transacción que activa la cuenta: la cuenta queda con los datos de quien demostró tener el código.

    Cada fallo cuenta; con 5 el código se anula. Una cuenta que no está pendiente (no existe, ya activa,
    desactivada o eliminada) siempre da None: quien llama no puede distinguir los casos.
    """
    email = (email or '').strip().lower()
    with transaction.atomic():
        actual = Comprador.objects.select_for_update().filter(
            email=email, verificado_en__isnull=True, eliminado_en__isnull=True).first()
        ahora = timezone.now()
        if (actual is None or not actual.codigo_hash or actual.codigo_vence is None or actual.codigo_vence <= ahora
                or actual.intentos_codigo >= MAX_INTENTOS):
            return None
        if not constant_time_compare(_hash(actual.pk, _solo_digitos(codigo)), actual.codigo_hash):
            actual.intentos_codigo += 1
            if actual.intentos_codigo >= MAX_INTENTOS:
                actual.codigo_hash = ''
                actual.codigo_vence = None
            actual.save(update_fields=['intentos_codigo', 'codigo_hash', 'codigo_vence'])
            return None
        actual.nombre = (perfil['nombre'] or '').strip()
        actual.telefono = perfil['telefono'] or ''
        actual.password = perfil['password']
        actual.verificado_en = ahora
        actual.activo = True
        actual.codigo_hash = ''
        actual.codigo_vence = None
        actual.intentos_codigo = 0
        actual.save(update_fields=['nombre', 'telefono', 'password', 'verificado_en', 'activo', 'codigo_hash',
                                   'codigo_vence', 'intentos_codigo'])
        consentimientos.otorgar(actual, ConsentimientoComprador.TERMINOS_PLATAFORMA, version=perfil['terminos'])
        return actual
