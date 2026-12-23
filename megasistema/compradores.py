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
from .models import Comprador

CLAVE_SESION = 'comprador_id'
CLAVE_REGISTRO = 'comprador_registro'  # datos del registro en curso en ESTE navegador (no en la base)
SEGUNDOS_ENTRE_CODIGOS = 60


@lru_cache(maxsize=1)
def _hash_falso():
    # Con él se compara cuando el correo no existe: el tiempo de respuesta no delata cuentas.
    return make_password('cuenta-que-no-existe')


def normalizar_correo(email):
    return (email or '').strip().lower()


def _es_pendiente(comprador):
    return comprador.verificado_en is None and comprador.eliminado_en is None


def iniciar_registro(email):
    """Deja la cuenta PENDIENTE de ese correo (solo el correo) para poder mandarle un código. No guarda datos de nadie.

    Devuelve el `Comprador` pendiente, o None si el correo ya tiene una cuenta verificada, desactivada o eliminada:
    en ese caso no se toca nada y quien llama responde igual que si lo hubiera creado (no revela que existe).

    Por qué la fila no guarda nombre ni contraseña: quien pide el código no demuestra ser dueño del correo; el dueño es
    quien lo recibe. Si la fila guardara lo que escribió el primero (o el último) que se registró, un tercero podría
    dejar su contraseña en la cuenta de otra persona (pre-secuestro). Esos datos viajan en la sesión del navegador que
    se registró y se guardan al verificar el código (`codigos.verificar`), con los de quien lo verifica.
    """
    email = normalizar_correo(email)
    try:
        with transaction.atomic():
            comprador = Comprador.objects.select_for_update().filter(email=email).first()
            if comprador is None:
                return Comprador.objects.create(email=email, nombre='', telefono='', password=make_password(None))
            return comprador if _es_pendiente(comprador) else None
    except IntegrityError:  # otra petición creó el mismo correo en el mismo instante
        comprador = Comprador.objects.filter(email=email).first()
        return comprador if comprador is not None and _es_pendiente(comprador) else None


def recordar_registro(request, datos):
    """Guarda en la sesión de ESTE navegador lo que escribió quien se registró (ya con la contraseña en hash)."""
    request.session[CLAVE_REGISTRO] = {
        'email': normalizar_correo(datos['email']), 'nombre': datos['nombre'], 'telefono': datos['telefono'],
        'password': make_password(datos['password']),  # se calcula siempre: el costo no delata si el correo existía
        'terminos': consentimientos.VERSION_TEXTOS,  # versión que vio al marcar la casilla
    }


def registro_en_curso(request):
    """Lo que este navegador dejó al registrarse, o None (también si la sesión trae un formato que no es este)."""
    datos = request.session.get(CLAVE_REGISTRO)
    claves = {'email', 'nombre', 'telefono', 'password', 'terminos'}
    if not isinstance(datos, dict) or not claves <= set(datos) or not datos['email']:
        return None
    return datos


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
    request.session.pop(CLAVE_REGISTRO, None)
    Comprador.objects.filter(pk=comprador.pk).update(ultimo_ingreso=timezone.now())


def cerrar_sesion(request):
    """Solo quita la clave del comprador: no cierra la sesión de una tienda ni la del panel."""
    request.session.pop(CLAVE_SESION, None)
