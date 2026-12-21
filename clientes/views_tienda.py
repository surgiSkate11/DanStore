"""Ingreso, primer acceso y salida de los clientes de la tienda online (tienda T2/T8/T9).

Las cuentas las crea el personal desde el sistema (no hay registro libre). Solo funcionan si la empresa tiene la
tienda abierta (módulo `tienda` en el plan y acceso vigente); si no, 404. La empresa sale de la URL (slug).
"""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from empresas.models import Empresa
from empresas.modulos import tienda_abierta

from resenas.forms import ResenaForm
from resenas.servicio import ResenaRechazada, crear_resena
from ventas.models import Venta

from .cuentas import (
    autenticar, cerrar_sesion, cuenta_de_la_sesion, cuenta_en_primer_acceso, descartar_clave_temporal,
    establecer_contrasena, iniciar_sesion, marcar_primer_acceso, verificar_clave_temporal,
)
from .forms_tienda import CrearContrasenaForm, IngresoClienteForm

LIMITE_INGRESOS_POR_IP = '10/m'
MENSAJE_CREDENCIALES = 'Usuario o contraseña incorrectos.'
MENSAJE_GRACIAS = '¡Gracias por tu reseña! Ya se muestra en la tienda.'


def _tienda(slug):
    empresa = get_object_or_404(Empresa, slug=slug)
    if not tienda_abierta(empresa):
        raise Http404
    return empresa


def _destino(empresa):
    return redirect('tienda_publica', slug=empresa.slug)


@never_cache
@ratelimit(group='clientes.tienda_ingresar', key='ip', rate=LIMITE_INGRESOS_POR_IP, method='POST', block=True)
def tienda_ingresar(request, slug):
    """Cédula o correo + contraseña. Con la clave temporal (primer acceso o recuperación) pide crear la contraseña."""
    empresa = _tienda(slug)
    form = IngresoClienteForm(request.POST or None)
    error = None
    if request.method == 'POST' and form.is_valid():
        usuario, clave = form.cleaned_data['usuario'], form.cleaned_data['password']
        cuenta = autenticar(empresa, usuario, clave)
        if cuenta is not None:
            descartar_clave_temporal(cuenta)
            iniciar_sesion(request, cuenta)
            return _destino(empresa)
        temporal = verificar_clave_temporal(empresa, usuario, clave)
        if temporal is not None:
            marcar_primer_acceso(request, temporal)
            return redirect('tienda_activar', slug=empresa.slug)
        error = MENSAJE_CREDENCIALES
    return render(request, 'tienda/cuenta.html', {'empresa': empresa, 'form': form, 'modo': 'ingreso',
                                                  'error': error})


@never_cache
@ratelimit(group='clientes.tienda_activar', key='ip', rate=LIMITE_INGRESOS_POR_IP, method='POST', block=True)
def tienda_activar(request, slug):
    """Tienda T9 (S14): crear la contraseña propia tras ingresar con la clave temporal (primer acceso o recuperación)."""
    empresa = _tienda(slug)
    if cuenta_en_primer_acceso(request, empresa) is None:
        return redirect('tienda_ingresar', slug=empresa.slug)
    form = CrearContrasenaForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        cuenta = establecer_contrasena(request, empresa, form.cleaned_data['password'])
        if cuenta is None:
            return redirect('tienda_ingresar', slug=empresa.slug)
        iniciar_sesion(request, cuenta)
        return _destino(empresa)
    return render(request, 'tienda/cuenta.html', {'empresa': empresa, 'form': form, 'modo': 'activacion'})


@require_POST
def tienda_salir(request, slug):
    empresa = get_object_or_404(Empresa, slug=slug)
    cerrar_sesion(request, empresa)
    return _destino(empresa)


@never_cache
def tienda_mis_pedidos(request, slug):
    """Pedidos de la cuenta que ingresó en ESTA tienda, con la reseña de cada pedido completado (P3, S1)."""
    empresa = _tienda(slug)
    cuenta = cuenta_de_la_sesion(request, empresa)
    if cuenta is None:
        return redirect('tienda_ingresar', slug=empresa.slug)
    pedidos = (Venta.objects.filter(empresa=empresa, cuenta_cliente=cuenta)
               .select_related('resena').order_by('-fecha', '-id'))
    return render(request, 'tienda/mis_pedidos.html', {'empresa': empresa, 'cuenta': cuenta, 'pedidos': pedidos})


@require_POST
def resena_crear(request, slug, token):
    """Reseña de un pedido propio y completado. Rechaza sin crear nada (ver `resenas.servicio`)."""
    empresa = _tienda(slug)
    cuenta = cuenta_de_la_sesion(request, empresa)
    if cuenta is None:
        return redirect('tienda_ingresar', slug=empresa.slug)
    # El pedido se busca por su token dentro de la tienda y de la cuenta: el de otro cliente es un 404.
    venta = get_object_or_404(Venta, token=token, empresa=empresa, cuenta_cliente=cuenta)
    formulario = ResenaForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, formulario.primer_error())
        return redirect('tienda_mis_pedidos', slug=empresa.slug)
    try:
        crear_resena(cuenta, venta, formulario.cleaned_data['estrellas'], formulario.cleaned_data['comentario'])
    except ResenaRechazada as error:
        messages.error(request, str(error))
    else:
        messages.success(request, MENSAJE_GRACIAS)
    return redirect('tienda_mis_pedidos', slug=empresa.slug)
