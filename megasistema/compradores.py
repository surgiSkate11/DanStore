"""Cuenta única del comprador (F6): registro, ingreso y sesión propia. Una función por regla; las vistas solo llaman.

Sesión separada: la clave `comprador_id` es propia. No toca `tienda_cliente_<empresa_id>` (clientes de una tienda) ni
la sesión de Django del panel (`request.user`): no usa `login()` de `django.contrib.auth`. Al ingresar se rota la clave
de sesión (`cycle_key`, conserva el resto de los datos) y al salir solo se quita `comprador_id`.

Nada de aquí lee ni escribe `clientes.Cliente` ni `CuentaCliente`.
"""
import hashlib
from functools import lru_cache

from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import caches
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import consentimientos
from .models import Comprador, ConsentimientoComprador

CLAVE_SESION = 'comprador_id'
CLAVE_PENDIENTE = 'comprador_pendiente'  # correo del registro en curso en ESTE navegador
SEGUNDOS_ENTRE_CODIGOS = 60


@lru_cache(maxsize=1)
def _hash_falso():
    # Con él se compara cuando el correo no existe: el tiempo de respuesta no delata cuentas.
    return make_password('cuenta-que-no-existe')


def normalizar_correo(email):
    return (email or '').strip().lower()


def _es_pendiente(comprador):
    return comprador.verificado_en is None and comprador.eliminado_en is None


def registrar(nombre, email, telefono, password):
    """Crea (o actualiza) la cuenta PENDIENTE y registra el consentimiento de los términos, en una transacción.

    Devuelve el `Comprador` pendiente, o None si el correo ya tiene una cuenta verificada, desactivada o eliminada:
    en ese caso no se toca nada y quien llama responde igual que si lo hubiera creado (no revela que existe).
    Quien llama ya validó la casilla de términos: sin consentimiento no se llega aquí.
    """
    email = normalizar_correo(email)
    clave = make_password(password)  # se hace siempre: el costo no delata si la cuenta existía
    try:
        with transaction.atomic():
            comprador = Comprador.objects.select_for_update().filter(email=email).first()
            if comprador is None:
                comprador = Comprador.objects.create(email=email, nombre=nombre, telefono=telefono, password=clave)
            elif _es_pendiente(comprador):
                comprador.nombre, comprador.telefono, comprador.password = nombre.strip(), telefono, clave
                comprador.save(update_fields=['nombre', 'telefono', 'password'])
            else:
                return None
            consentimientos.otorgar(comprador, ConsentimientoComprador.TERMINOS_PLATAFORMA)
    except IntegrityError:  # otra petición creó el mismo correo en el mismo instante
        return None
    return comprador


def puede_enviar_codigo(email):
    """True si ya pasó un minuto desde el último código pedido para ese correo (exista o no la cuenta).

    Se marca por correo en la caché del límite de intentos, antes de mirar la base: la respuesta es la misma haya o no
    una cuenta, así no se descubre qué correos están registrados.
    """
    clave = 'megasistema:codigo:' + hashlib.sha256(normalizar_correo(email).encode()).hexdigest()
    return caches['ratelimit'].add(clave, 1, timeout=SEGUNDOS_ENTRE_CODIGOS)


def autenticar(email, password):
    """El comprador activo con ese correo y contraseña, o None. Mismo costo y mismo resultado si no existe."""
    comprador = Comprador.objects.filter(email=normalizar_correo(email), activo=True, verificado_en__isnull=False,
                                         eliminado_en__isnull=True).first()
    if comprador is None:
        check_password(password or '', _hash_falso())
        return None
    return comprador if check_password(password or '', comprador.password) else None


def comprador_de_la_sesion(request):
    """El comprador con sesión en este navegador, o None. Una sesión con una cuenta que ya no vale se descarta."""
    comprador_id = request.session.get(CLAVE_SESION)
    if not comprador_id:
        return None
    comprador = None
    if isinstance(comprador_id, int):
        comprador = Comprador.objects.filter(pk=comprador_id, activo=True, verificado_en__isnull=False,
                                             eliminado_en__isnull=True).first()
    if comprador is None:
        request.session.pop(CLAVE_SESION, None)
    return comprador


def iniciar_sesion(request, comprador):
    request.session.cycle_key()  # nueva clave de sesión al ingresar (evita fijación de sesión); conserva los datos
    request.session[CLAVE_SESION] = comprador.pk
    request.session.pop(CLAVE_PENDIENTE, None)
    Comprador.objects.filter(pk=comprador.pk).update(ultimo_ingreso=timezone.now())


def cerrar_sesion(request):
    """Solo quita la clave del comprador: no cierra la sesión de una tienda ni la del panel."""
    request.session.pop(CLAVE_SESION, None)


def recordar_pendiente(request, email):
    request.session[CLAVE_PENDIENTE] = normalizar_correo(email)


def correo_pendiente(request):
    return request.session.get(CLAVE_PENDIENTE) or ''


def olvidar_pendiente(request):
    request.session.pop(CLAVE_PENDIENTE, None)
