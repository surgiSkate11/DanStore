"""Mega sistema F4: contador de visitas del directorio, sin IP, sin cookie propia y sin id de persona.

Reglas:
- Solo cuenta `GET` a una página de negocio que existe y que el directorio puede mostrar.
- Las visitas del superadmin no cuentan (es quien prueba y mira).
- A lo más UNA escritura por sesión de Django, día y negocio: la marca vive en `request.session` (clave acotada,
  solo del día de hoy y con tope de negocios). No se crea una sesión solo para contar: quien no tiene sesión
  todavía no se cuenta (así el contador no agrega ninguna cookie ni identificador nuevos).
- La suma es atómica (`F('total') + 1`), sin leer la fila antes.
"""
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from usuarios.utils import es_superadmin

from .models import VisitaDia

CLAVE_SESION = 'mega_visitas'
MAX_NEGOCIOS_POR_SESION = 20


def hoy():
    return timezone.localdate()


def _sumar(empresa, fecha, origen):
    filas = VisitaDia.objects.filter(empresa=empresa, fecha=fecha, origen=origen)
    if filas.update(total=F('total') + 1):
        return
    try:
        with transaction.atomic():
            VisitaDia.objects.create(empresa=empresa, fecha=fecha, origen=origen, total=1)
    except IntegrityError:  # otra visita creó la fila a la vez: se suma a la suya
        filas.update(total=F('total') + 1)


def registrar(request, empresa, origen='explorar'):
    """Cuenta la visita si corresponde. Devuelve True solo si escribió."""
    if request.method != 'GET' or es_superadmin(request.user):
        return False
    sesion = request.session
    if sesion.session_key is None:
        return False  # sin sesión no se cuenta: no se crea una solo para esto
    fecha = hoy()
    marca = sesion.get(CLAVE_SESION)
    vistos = []
    if isinstance(marca, dict) and marca.get('f') == fecha.isoformat() and isinstance(marca.get('e'), list):
        vistos = [v for v in marca['e'] if isinstance(v, str)][:MAX_NEGOCIOS_POR_SESION]
    clave = f'{origen}:{empresa.pk}'
    if clave in vistos or len(vistos) >= MAX_NEGOCIOS_POR_SESION:
        return False
    _sumar(empresa, fecha, origen)
    sesion[CLAVE_SESION] = {'f': fecha.isoformat(), 'e': vistos + [clave]}
    return True
