"""Sesión de los clientes de la tienda online (tienda T2, S3).

Cada tienda guarda su propia clave de sesión (`tienda_cliente_<empresa_id>`): ingresar en la
tienda A no abre la B. La cuenta se busca SIEMPRE junto con la empresa, así un id copiado de
otra tienda no sirve. No toca `request.user`: un cliente nunca queda logueado en el panel.
"""
import logging
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import CuentaCliente, normalizar_cedula

logger = logging.getLogger(__name__)

# Hash con el que se compara cuando el correo no existe: el tiempo de respuesta no delata cuentas.
_HASH_FALSO = make_password('cuenta-que-no-existe')


def clave_sesion(empresa):
    return f'tienda_cliente_{empresa.pk}'


def cuenta_de_la_sesion(request, empresa):
    """La cuenta que ingresó en ESTA tienda; sin sesión de la tienda, la que el comprador global tiene vinculada aquí.

    Referidos R2e (decisión del dueño: «Sí, si ya está vinculado a ese negocio»): el vínculo lo crea el comprador con su
    consentimiento; aquí solo se lee. Sin vínculo vigente con ESTA empresa (o sin sesión global) es un invitado.
    """
    cuenta_id = request.session.get(clave_sesion(empresa))
    if not cuenta_id:
        from megasistema import enlace  # aquí dentro: `megasistema` importa `clientes`
        try:
            return enlace.cuenta_vinculada(request, empresa)
        except Exception:  # un fallo del mega sistema nunca tumba la tienda: se trata como invitado
            logger.exception('No se pudo leer el vínculo del comprador (empresa %s)', empresa.pk)
            return None
    return CuentaCliente.objects.filter(pk=cuenta_id, empresa=empresa, activa=True).first()


def iniciar_sesion(request, cuenta):
    request.session.cycle_key()  # nueva clave de sesión al ingresar (evita fijación de sesión)
    request.session[clave_sesion(cuenta.empresa)] = cuenta.pk
    CuentaCliente.objects.filter(pk=cuenta.pk).update(ultimo_ingreso=timezone.now())


def cerrar_sesion(request, empresa):
    request.session.pop(clave_sesion(empresa), None)


def autenticar(empresa, usuario, password):
    """Tienda T8: `usuario` es la cédula o el correo. Mismo mensaje y mismo costo si no existe (no delata cuentas)."""
    usuario = (usuario or '').strip()
    cuentas = CuentaCliente.objects.filter(empresa=empresa, activa=True)
    if '@' in usuario:
        cuenta = cuentas.filter(email__iexact=usuario).first()
    else:
        cedula = normalizar_cedula(usuario)
        cuenta = cuentas.filter(cedula=cedula).first() if cedula else None
    if cuenta is None or not cuenta.tiene_contrasena:
        check_password(password or '', _HASH_FALSO)
        return None
    return cuenta if check_password(password or '', cuenta.password) else None


def crear_cuenta(empresa, nombre, telefono, email, password, cedula=''):
    return CuentaCliente.objects.create(empresa=empresa, nombre=nombre, telefono=telefono, email=email,
                                        cedula=cedula, password=make_password(password))


# ── Tienda T8/T9 (S12-S14): el personal crea la cuenta; el cliente entra con su cédula y una clave temporal ──
# Sin 0/O ni 1/I/L para que no se confundan al leerla impresa.
ALFABETO_CODIGO = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
LARGO_CODIGO = 8
DIAS_CODIGO = 7
MAX_INTENTOS_CODIGO = 5
MINUTOS_PRIMER_ACCESO = 15


def normalizar_codigo(texto):
    """Solo los símbolos del alfabeto (cualquier otro carácter, acentos incluidos, se descarta)."""
    return ''.join(c for c in (texto or '').upper() if c in ALFABETO_CODIGO)


def formatear_codigo(codigo):
    return f'{codigo[:4]}-{codigo[4:]}' if codigo else ''


def generar_codigo(cuenta):
    """Clave temporal nueva (anula la anterior). Se guarda cifrada; se devuelve para mostrarla e imprimirla."""
    codigo = ''.join(secrets.choice(ALFABETO_CODIGO) for _ in range(LARGO_CODIGO))
    cuenta.codigo_activacion = codigo
    cuenta.codigo_vence = timezone.now() + timedelta(days=DIAS_CODIGO)
    cuenta.intentos_activacion = 0
    cuenta.save(update_fields=['codigo_activacion', 'codigo_vence', 'intentos_activacion'])
    return codigo


def codigo_vigente(cuenta):
    return bool(cuenta.codigo_activacion and cuenta.codigo_vence and cuenta.codigo_vence > timezone.now()
                and cuenta.intentos_activacion < MAX_INTENTOS_CODIGO)


class AccesoRechazado(Exception):
    """El personal no puede dar acceso a este cliente; el mensaje es para el toast."""


def dar_acceso_desde_caja(empresa, cliente):
    """Crea (o reutiliza) la cuenta del cliente con su cédula y le da una clave temporal.

    Devuelve (cuenta, codigo, restablecida). Si la cuenta ya estaba activa, la clave temporal sirve para recuperar
    el acceso: su contraseña actual sigue valiendo hasta que la use (nadie puede dejarlo afuera).
    """
    from ventas.models import es_consumidor_final, solo_nueves
    cedula = normalizar_cedula(cliente.ruc_cedula)
    if not cedula or es_consumidor_final(cedula) or solo_nueves(cedula):
        raise AccesoRechazado('El consumidor final no puede tener cuenta.')
    with transaction.atomic():
        cuenta = _cuenta_bloqueada_o_nueva(empresa, cliente, cedula)
        restablecida = cuenta.tiene_contrasena
        return cuenta, generar_codigo(cuenta), restablecida


def _cuenta_bloqueada_o_nueva(empresa, cliente, cedula):
    # Tienda T3: un registro propio sin verificar con esa cédula no reserva la cuenta; el alta en caja manda.
    CuentaCliente.objects.filter(empresa=empresa, cedula=cedula, pendiente_verificacion=True).delete()
    cuenta = CuentaCliente.objects.select_for_update().filter(empresa=empresa, cedula=cedula).first()
    if cuenta is not None:
        return cuenta
    try:
        with transaction.atomic():
            # El correo de la ficha Cliente NO se copia: la ficha se comparte entre empresas (aislamiento).
            return CuentaCliente.objects.create(
                empresa=empresa, nombre=cliente.nombre[:120], telefono=(cliente.telefono or '')[:25],
                cedula=cedula, origen='cajero', password=make_password(None), cliente=cliente)
    except IntegrityError:  # otra caja la creó en el mismo instante: se usa esa
        return CuentaCliente.objects.select_for_update().get(empresa=empresa, cedula=cedula)


def asegurar_acceso_tienda(empresa, cliente):
    """Tienda T10: al registrar al cliente o venderle, su cuenta de la tienda se crea sola.

    Reglas para no generar claves de más: una cuenta activa (ya creó su contraseña) o desactivada no se toca;
    una pendiente con clave vigente conserva LA MISMA clave; solo si venció se emite otra. Devuelve
    (cuenta, codigo_nuevo) o (None, None) si no corresponde (sin módulo tienda, consumidor final, sin cédula).
    """
    from empresas.modulos import empresa_tiene_modulo
    from ventas.models import es_consumidor_final, solo_nueves
    cedula = normalizar_cedula(getattr(cliente, 'ruc_cedula', ''))
    if (cliente is None or not cedula or es_consumidor_final(cedula) or solo_nueves(cedula)
            or not empresa_tiene_modulo(empresa, 'tienda')):
        return None, None
    with transaction.atomic():
        cuenta = _cuenta_bloqueada_o_nueva(empresa, cliente, cedula)
        if not cuenta.activa or cuenta.tiene_contrasena or codigo_vigente(cuenta):
            return cuenta, None
        return cuenta, generar_codigo(cuenta)


def descartar_clave_temporal(cuenta):
    """Al entrar con su contraseña, una clave de recuperación pendiente ya no hace falta: se anula."""
    if cuenta.codigo_activacion:
        CuentaCliente.objects.filter(pk=cuenta.pk).update(codigo_activacion='', codigo_vence=None,
                                                          intentos_activacion=0)


def verificar_clave_temporal(empresa, usuario, codigo):
    """Cuenta cuya clave temporal coincide (mismo empresa, vigente) o None. Cada fallo cuenta; 5 la anulan."""
    cedula = normalizar_cedula(usuario) if '@' not in (usuario or '') else ''
    with transaction.atomic():
        cuenta = CuentaCliente.objects.select_for_update().filter(empresa=empresa, cedula=cedula, activa=True).first() \
            if cedula else None
        if cuenta is None or not codigo_vigente(cuenta):
            return None
        if not secrets.compare_digest(normalizar_codigo(codigo).encode(), cuenta.codigo_activacion.encode()):
            cuenta.intentos_activacion += 1
            if cuenta.intentos_activacion >= MAX_INTENTOS_CODIGO:
                cuenta.codigo_activacion = ''  # anulada: hay que pedir otra en caja
            cuenta.save(update_fields=['intentos_activacion', 'codigo_activacion'])
            return None
        return cuenta


def _clave_primer_acceso(empresa):
    return f'tienda_primer_acceso_{empresa.pk}'


def marcar_primer_acceso(request, cuenta):
    """Tras validar la clave temporal: todavía NO entra; puede crear su contraseña durante 15 minutos."""
    request.session.cycle_key()
    request.session[_clave_primer_acceso(cuenta.empresa)] = {
        'cuenta': cuenta.pk, 'vence': cuenta.codigo_vence.isoformat(),
        'hasta': (timezone.now() + timedelta(minutes=MINUTOS_PRIMER_ACCESO)).isoformat()}


def cuenta_en_primer_acceso(request, empresa):
    """La cuenta que validó su clave temporal en esta sesión, si esa clave sigue siendo la vigente."""
    from datetime import datetime
    datos = request.session.get(_clave_primer_acceso(empresa)) or {}
    try:
        hasta = datetime.fromisoformat(datos['hasta'])
    except (KeyError, TypeError, ValueError):
        return None
    if hasta < timezone.now():
        return None
    cuenta = CuentaCliente.objects.filter(pk=datos.get('cuenta'), empresa=empresa, activa=True).first()
    if cuenta is None or not codigo_vigente(cuenta) or cuenta.codigo_vence.isoformat() != datos.get('vence'):
        return None  # la clave se usó, venció o el cajero emitió otra
    return cuenta


@transaction.atomic
def establecer_contrasena(request, empresa, password):
    cuenta = cuenta_en_primer_acceso(request, empresa)
    if cuenta is None:
        return None
    cuenta = CuentaCliente.objects.select_for_update().get(pk=cuenta.pk)
    cuenta.password = make_password(password)
    cuenta.codigo_activacion = ''
    cuenta.codigo_vence = None
    cuenta.intentos_activacion = 0
    cuenta.save(update_fields=['password', 'codigo_activacion', 'codigo_vence', 'intentos_activacion'])
    request.session.pop(_clave_primer_acceso(empresa), None)
    return cuenta


def acceso_pendiente_de_venta(venta):
    """Cuenta de la misma empresa con la cédula de esta venta y una clave temporal vigente, o None."""
    cedula = normalizar_cedula(venta.ruc_cliente or getattr(venta.cliente, 'ruc_cedula', ''))
    if not cedula:
        return None
    cuenta = CuentaCliente.objects.filter(empresa=venta.empresa_id, cedula=cedula, activa=True).first()
    return cuenta if cuenta is not None and codigo_vigente(cuenta) else None
