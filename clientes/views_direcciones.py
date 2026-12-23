"""Direcciones de entrega guardadas del cliente, desde «Mi cuenta» de la tienda online (P2 T1: S2).

Solo para el cliente que ingresó en ESTA tienda y solo sus direcciones: la de otro cliente o la de otra tienda
responde 404, igual que una que no existe.
"""
from functools import wraps

from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from . import direcciones
from .cuentas import cuenta_de_la_sesion
from .forms_tienda import DireccionEntregaForm
from .views_tienda import _tienda


def con_cuenta(vista):
    """La tienda tiene que estar abierta y el cliente haber ingresado en ella; si no, a ingresar."""
    @wraps(vista)
    def envuelta(request, slug, *args, **kwargs):
        empresa = _tienda(slug)
        cuenta = cuenta_de_la_sesion(request, empresa)
        if cuenta is None:
            return redirect('tienda_ingresar', slug=empresa.slug)
        return vista(request, empresa, cuenta, *args, **kwargs)
    return never_cache(envuelta)


def _direccion_o_404(cuenta, direccion_id):
    direccion = direcciones.direccion_de_la_cuenta(cuenta, direccion_id)
    if direccion is None:
        raise Http404
    return direccion


def _volver(empresa):
    return redirect('tienda_mis_direcciones', slug=empresa.slug)


def _pagina_direcciones(request, empresa, cuenta, form, status=200):
    return render(request, 'clientes/tienda_mis_direcciones.html', {
        'empresa': empresa, 'cuenta': cuenta, 'form': form,
        'direcciones': cuenta.direcciones.select_related('zona'),
        'maximo': direcciones.DireccionEntrega.MAXIMO_POR_CUENTA,
    }, status=status)


@con_cuenta
def mis_direcciones(request, empresa, cuenta):
    return _pagina_direcciones(request, empresa, cuenta, DireccionEntregaForm(empresa=empresa))


def _datos(form):
    datos = form.cleaned_data
    return (datos['alias'], datos['direccion'], datos['zona'], datos['referencia'], datos['predeterminada'],
            datos['latitud'], datos['longitud'])


@con_cuenta
@require_POST
def direccion_nueva(request, empresa, cuenta):
    form = DireccionEntregaForm(request.POST, empresa=empresa)
    if form.is_valid():
        try:
            direcciones.crear_direccion(cuenta, *_datos(form))
        except direcciones.MaximoDirecciones as exc:
            form.add_error(None, exc.mensaje)
        else:
            return _volver(empresa)
    return _pagina_direcciones(request, empresa, cuenta, form, status=400)


@con_cuenta
@require_http_methods(['GET', 'POST'])
def direccion_editar(request, empresa, cuenta, direccion_id):
    direccion = _direccion_o_404(cuenta, direccion_id)
    if request.method == 'POST':
        form = DireccionEntregaForm(request.POST, empresa=empresa)
        if form.is_valid():
            direcciones.editar_direccion(direccion, *_datos(form))
            return _volver(empresa)
        status = 400
    else:
        form = DireccionEntregaForm(empresa=empresa, initial={
            'alias': direccion.alias, 'direccion': direccion.direccion, 'zona': direccion.zona_id,
            'referencia': direccion.referencia, 'predeterminada': direccion.predeterminada,
            'latitud': direccion.latitud, 'longitud': direccion.longitud})
        status = 200
    return render(request, 'clientes/tienda_direccion_editar.html',
                  {'empresa': empresa, 'cuenta': cuenta, 'form': form, 'direccion': direccion}, status=status)


@con_cuenta
@require_POST
def direccion_eliminar(request, empresa, cuenta, direccion_id):
    direcciones.eliminar_direccion(_direccion_o_404(cuenta, direccion_id))
    return _volver(empresa)


@con_cuenta
@require_POST
def direccion_predeterminada(request, empresa, cuenta, direccion_id):
    direcciones.marcar_predeterminada(_direccion_o_404(cuenta, direccion_id))
    return _volver(empresa)
