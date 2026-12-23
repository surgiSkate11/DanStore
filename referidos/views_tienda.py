"""Enlace de invitación y registro por invitación en la tienda pública (R1b, S5, S7, S8, S12).

La empresa sale SIEMPRE del slug de la dirección. El código del enlace se resuelve solo dentro de esa empresa y solo
con el programa activo; sin código válido en la sesión no hay registro (404). Nada de esto toca `request.user`.
"""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from clientes.cuentas import cuenta_de_la_sesion, iniciar_sesion
from clientes.views_tienda import _tienda

from tiendita_project.utils import obtener_ip_cliente

from . import servicio
from .forms import InvitacionForm

LIMITE_REGISTROS_POR_IP = '10/m'
LIMITE_ENLACES_POR_IP = '60/m'


def _clave(empresa):
    return f'referido_{empresa.pk}'


@never_cache
@require_http_methods(['GET', 'HEAD'])
@ratelimit(group='referidos.enlace', key='ip', rate=LIMITE_ENLACES_POR_IP, method=['GET', 'HEAD'], block=True)
def referido_enlace(request, slug, codigo):
    """`/tienda/<slug>/r/<código>/`: guarda el código en la sesión (si es de ESTA empresa) y lleva a la invitación."""
    empresa = _tienda(slug)
    referidor = servicio.cuenta_por_codigo(empresa, codigo) if servicio.programa_activo(empresa) else None
    if referidor is None:
        raise Http404
    if cuenta_de_la_sesion(request, empresa) is not None:  # una persona ya registrada no se vuelve referido
        messages.info(request, servicio.MSG_YA_CLIENTE)
        return redirect('tienda_publica', slug=empresa.slug)
    request.session[_clave(empresa)] = referidor.codigo_referido
    return redirect('referido_invitacion', slug=empresa.slug)


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='referidos.invitacion', key='ip', rate=LIMITE_REGISTROS_POR_IP, method='POST', block=True)
def referido_invitacion(request, slug):
    """Registro SOLO por invitación: nombre, cédula, correo, teléfono y contraseña. Sin código válido, 404."""
    empresa = _tienda(slug)
    referidor = None
    if servicio.programa_activo(empresa) is not None:
        referidor = servicio.cuenta_por_codigo(empresa, request.session.get(_clave(empresa)))
    if referidor is None:
        request.session.pop(_clave(empresa), None)
        raise Http404
    if cuenta_de_la_sesion(request, empresa) is not None:
        messages.info(request, servicio.MSG_YA_CLIENTE)
        return redirect('tienda_publica', slug=empresa.slug)
    form = InvitacionForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            cuenta, envio = servicio.registrar_por_invitacion(empresa, referidor, form.cleaned_data,
                                                              servicio.huella_de(request),
                                                              obtener_ip_cliente(request))
        except servicio.RegistroRechazado as error:
            form.add_error(None, str(error))
        else:
            iniciar_sesion(request, cuenta)
            request.session.pop(_clave(empresa), None)
            if envio == 'enviado':
                messages.success(request, f'Tu cuenta está lista. Te enviamos un código a {cuenta.email}.')
            else:
                messages.warning(request, 'Tu cuenta está lista, pero no pudimos enviar el código. '
                                          'Pídelo de nuevo aquí abajo.')
            return redirect('tienda_mi_cuenta', slug=empresa.slug)
    return render(request, 'tienda/cuenta.html', {
        'empresa': empresa, 'form': form, 'modo': 'invitacion', 'invita': servicio.primer_nombre(referidor)})
