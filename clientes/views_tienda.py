"""Registro, ingreso y salida de los clientes de la tienda online (tienda T2, S3).

Solo funcionan si la empresa tiene la tienda abierta (módulo `tienda` en el plan y acceso vigente);
si no, 404. La empresa sale de la URL (slug); la cuenta, siempre de esa empresa.
"""
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from empresas.models import Empresa
from empresas.modulos import tienda_abierta

from .cuentas import (
    MENSAJE_ACTIVACION_INVALIDA, activar_cuenta, autenticar, cerrar_sesion, crear_cuenta, cuenta_de_la_sesion,
    iniciar_sesion,
)
from .forms_tienda import (
    MENSAJE_CEDULA_DUPLICADA, MENSAJE_CORREO_DUPLICADO, ActivacionForm, IngresoClienteForm, RegistroClienteForm,
)

LIMITE_INGRESOS_POR_IP = '10/m'
MENSAJE_CREDENCIALES = 'Usuario o contraseña incorrectos.'


def _tienda(slug):
    empresa = get_object_or_404(Empresa, slug=slug)
    if not tienda_abierta(empresa):
        raise Http404
    return empresa


def _destino(empresa):
    return redirect('tienda_publica', slug=empresa.slug)


@never_cache
@ratelimit(group='clientes.tienda_registro', key='ip', rate=LIMITE_INGRESOS_POR_IP, method='POST', block=True)
def tienda_registro(request, slug):
    empresa = _tienda(slug)
    if cuenta_de_la_sesion(request, empresa):
        return _destino(empresa)
    form = RegistroClienteForm(empresa, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        datos = form.cleaned_data
        try:
            with transaction.atomic():
                cuenta = crear_cuenta(empresa, datos['nombre'].strip(), datos['telefono'].strip(),
                                      datos['email'], datos['password'], cedula=datos['cedula'])
        except IntegrityError:  # dos registros simultáneos con el mismo correo o la misma cédula
            form.add_error(None, f'{MENSAJE_CORREO_DUPLICADO} {MENSAJE_CEDULA_DUPLICADA}')
        else:
            iniciar_sesion(request, cuenta)
            return _destino(empresa)
    return render(request, 'tienda/cuenta.html', {'empresa': empresa, 'form': form, 'modo': 'registro'})


@never_cache
@ratelimit(group='clientes.tienda_ingresar', key='ip', rate=LIMITE_INGRESOS_POR_IP, method='POST', block=True)
def tienda_ingresar(request, slug):
    empresa = _tienda(slug)
    form = IngresoClienteForm(request.POST or None)
    error = None
    if request.method == 'POST' and form.is_valid():
        cuenta = autenticar(empresa, form.cleaned_data['usuario'], form.cleaned_data['password'])
        if cuenta is not None:
            iniciar_sesion(request, cuenta)
            return _destino(empresa)
        error = MENSAJE_CREDENCIALES
    return render(request, 'tienda/cuenta.html', {'empresa': empresa, 'form': form, 'modo': 'ingreso',
                                                  'error': error})


@require_POST
def tienda_salir(request, slug):
    empresa = get_object_or_404(Empresa, slug=slug)
    cerrar_sesion(request, empresa)
    return _destino(empresa)


@never_cache
@ratelimit(group='clientes.tienda_activar', key='ip', rate=LIMITE_INGRESOS_POR_IP, method='POST', block=True)
def tienda_activar(request, slug):
    """Tienda T8 (S12, S13): activar la cuenta creada en caja con la cédula y el código de la factura."""
    empresa = _tienda(slug)
    form = ActivacionForm(request.POST or None)
    error = None
    if request.method == 'POST' and form.is_valid():
        datos = form.cleaned_data
        cuenta = activar_cuenta(empresa, datos['cedula'], datos['codigo'], datos['password'])
        if cuenta is not None:
            iniciar_sesion(request, cuenta)
            return _destino(empresa)
        error = MENSAJE_ACTIVACION_INVALIDA
    return render(request, 'tienda/cuenta.html', {'empresa': empresa, 'form': form, 'modo': 'activacion',
                                                  'error': error})
