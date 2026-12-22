"""Registro de cuentas de la tienda (Tienda T3, S2): un solo camino para el registro libre y la invitación (R1b).

El registro libre deja la cuenta PENDIENTE (inactiva) hasta que el cliente confirma el código de 6 dígitos de su
correo (`clientes.verificacion`); la invitación crea la cuenta activa y le suma su referido con `al_crear`. En los
dos se guarda el consentimiento de términos y privacidad (y el de promociones si lo marcó). Todo se limita a la
empresa de la tienda. Un fallo del correo nunca rompe el registro: el cliente pide el código de nuevo.
"""
import logging
from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from . import consentimientos, verificacion
from .models import ConsentimientoCliente, CuentaCliente, normalizar_cedula, normalizar_telefono

registro = logging.getLogger(__name__)

HORAS_PENDIENTE = 24
SEGUNDOS_ENTRE_CODIGOS = 60
MENSAJE_NO_CREADA = 'No pudimos crear la cuenta con esos datos. Si ya te registraste antes, ingresa con tu correo.'


class CuentaYaExiste(Exception):
    """El correo o la cédula ya pertenecen a una cuenta de esta tienda."""


def _descartar_pendientes(empresa, email, cedula):
    """Un registro sin verificar no reserva el correo ni la cédula: se reemplaza; los de más de un día se limpian."""
    coincide = Q(email__iexact=email) | Q(creado_en__lt=timezone.now() - timedelta(hours=HORAS_PENDIENTE))
    if cedula:
        coincide |= Q(cedula=cedula)
    CuentaCliente.objects.filter(empresa=empresa, pendiente_verificacion=True).filter(coincide).delete()


def crear_cuenta_de_registro(empresa, datos, *, pendiente, huella='', ip='', al_crear=None):
    """Crea la cuenta con sus consentimientos y le manda el código. Devuelve `(cuenta, envio)`.

    `datos` ya viene validado (nombre, telefono, email, cedula, password, acepta_promociones): quien llama comprobó
    que aceptó términos y privacidad. `al_crear(cuenta)` corre en la misma transacción (si falla, no queda nada).
    Lanza `CuentaYaExiste` sin dejar nada guardado.
    """
    email = datos['email'].strip().lower()
    cedula = normalizar_cedula(datos.get('cedula'))
    try:
        with transaction.atomic():
            if pendiente:
                _descartar_pendientes(empresa, email, cedula)
            cuenta = CuentaCliente.objects.create(
                empresa=empresa, nombre=datos['nombre'], telefono=normalizar_telefono(datos['telefono']), email=email,
                cedula=cedula, password=make_password(datos['password']), huella_dispositivo=huella or '',
                activa=not pendiente, pendiente_verificacion=pendiente)
            consentimientos.otorgar(cuenta, ConsentimientoCliente.TERMINOS, ip)
            if datos.get('acepta_promociones'):
                for finalidad in consentimientos.FINALIDADES_COMERCIALES:
                    consentimientos.otorgar(cuenta, finalidad, ip)
            if al_crear is not None:
                al_crear(cuenta)
    except IntegrityError:  # el correo o la cédula ya son de otra cuenta (o se tomaron en el mismo instante)
        raise CuentaYaExiste from None
    return cuenta, enviar_codigo_seguro(cuenta)


def enviar_codigo_seguro(cuenta):
    try:
        return verificacion.enviar_codigo(cuenta, cuenta.email)
    except Exception:
        registro.exception('No se pudo enviar el código de verificación a la cuenta %s', cuenta.pk)
        return 'fallo'


def puede_reenviar(cuenta):
    """False si el último código se mandó hace menos de un minuto (el código vence 30 minutos después de enviarlo)."""
    if cuenta.codigo_verificacion_vence is None:
        return True
    enviado = cuenta.codigo_verificacion_vence - timedelta(minutes=verificacion.MINUTOS_CODIGO)
    return timezone.now() - enviado >= timedelta(seconds=SEGUNDOS_ENTRE_CODIGOS)


def activar(cuenta):
    """El cliente confirmó el código: la cuenta pendiente pasa a activa."""
    CuentaCliente.objects.filter(pk=cuenta.pk, empresa=cuenta.empresa_id, pendiente_verificacion=True).update(
        activa=True, pendiente_verificacion=False)
    cuenta.activa, cuenta.pendiente_verificacion = True, False


# ── Registro en curso (en la sesión, por tienda) ────────────────────────────────────────────────────────────────

def _clave_pendiente(empresa):
    return f'registro_pendiente_{empresa.pk}'


def recordar_pendiente(request, cuenta):
    request.session[_clave_pendiente(cuenta.empresa)] = cuenta.pk


def cuenta_pendiente(request, empresa):
    """La cuenta que este navegador está registrando en ESTA tienda y todavía no verificó, o None."""
    cuenta_id = request.session.get(_clave_pendiente(empresa))
    if not cuenta_id:
        return None
    return CuentaCliente.objects.filter(pk=cuenta_id, empresa=empresa, pendiente_verificacion=True).first()


def olvidar_pendiente(request, empresa):
    request.session.pop(_clave_pendiente(empresa), None)


# ── Pedido de invitado que se liga a la cuenta nueva (Tienda T3c: «Guardar mis datos para la próxima») ──────────

MAX_PEDIDOS_INVITADO = 10


def _clave_invitado(empresa):
    return f'pedidos_invitado_{empresa.pk}'


def _clave_pedido_en_registro(empresa):
    return f'registro_pedido_{empresa.pk}'


def recordar_pedido_invitado(request, empresa, token):
    """El pedido que este navegador acaba de hacer sin cuenta: solo con su token en la sesión se puede ligar."""
    tokens = [t for t in request.session.get(_clave_invitado(empresa), []) if t != str(token)]
    request.session[_clave_invitado(empresa)] = (tokens + [str(token)])[-MAX_PEDIDOS_INVITADO:]


def pedido_de_invitado(request, empresa, token):
    """El pedido de la tienda sin cuenta que este navegador hizo, o None (token ajeno, de otra tienda o ya ligado)."""
    from ventas.models import Venta
    token = str(token or '')
    if token not in request.session.get(_clave_invitado(empresa), []):
        return None
    try:
        return Venta.objects.filter(empresa=empresa, canal='tienda', cuenta_cliente__isnull=True,
                                    token=token).first()
    except (ValueError, ValidationError):
        return None


def recordar_pedido_en_registro(request, empresa, venta):
    if venta is None:
        request.session.pop(_clave_pedido_en_registro(empresa), None)
    else:
        request.session[_clave_pedido_en_registro(empresa)] = str(venta.token)


def ligar_pedido_en_registro(request, cuenta):
    """Al activarse la cuenta: el pedido de invitado de esta sesión pasa a ser de ella (misma tienda, mismo token)."""
    token = request.session.pop(_clave_pedido_en_registro(cuenta.empresa), None)
    venta = pedido_de_invitado(request, cuenta.empresa, token) if token else None
    if venta is not None:
        venta.__class__.objects.filter(pk=venta.pk, empresa=cuenta.empresa_id, cuenta_cliente__isnull=True).update(
            cuenta_cliente=cuenta)
