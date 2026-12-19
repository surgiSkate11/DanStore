"""Sesión de los clientes de la tienda online (tienda T2, S3).

Cada tienda guarda su propia clave de sesión (`tienda_cliente_<empresa_id>`): ingresar en la
tienda A no abre la B. La cuenta se busca SIEMPRE junto con la empresa, así un id copiado de
otra tienda no sirve. No toca `request.user`: un cliente nunca queda logueado en el panel.
"""
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from .models import CuentaCliente

# Hash con el que se compara cuando el correo no existe: el tiempo de respuesta no delata cuentas.
_HASH_FALSO = make_password('cuenta-que-no-existe')


def clave_sesion(empresa):
    return f'tienda_cliente_{empresa.pk}'


def cuenta_de_la_sesion(request, empresa):
    cuenta_id = request.session.get(clave_sesion(empresa))
    if not cuenta_id:
        return None
    return CuentaCliente.objects.filter(pk=cuenta_id, empresa=empresa, activa=True).first()


def iniciar_sesion(request, cuenta):
    request.session.cycle_key()  # nueva clave de sesión al ingresar (evita fijación de sesión)
    request.session[clave_sesion(cuenta.empresa)] = cuenta.pk
    CuentaCliente.objects.filter(pk=cuenta.pk).update(ultimo_ingreso=timezone.now())


def cerrar_sesion(request, empresa):
    request.session.pop(clave_sesion(empresa), None)


def autenticar(empresa, email, password):
    cuenta = CuentaCliente.objects.filter(empresa=empresa, email__iexact=(email or '').strip(), activa=True).first()
    if cuenta is None:
        check_password(password or '', _HASH_FALSO)
        return None
    return cuenta if check_password(password or '', cuenta.password) else None


def crear_cuenta(empresa, nombre, telefono, email, password):
    return CuentaCliente.objects.create(empresa=empresa, nombre=nombre, telefono=telefono, email=email,
                                        password=make_password(password))
