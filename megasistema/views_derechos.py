"""Derechos del comprador sobre su cuenta global (F8): descargar, eliminar, desvincular un negocio y revocar promociones.

Solo exigen la sesión del comprador: el interruptor del registro cierra el alta de cuentas nuevas, no estos derechos.
Todo se hace sobre el comprador de la SESIÓN y sobre vínculos SUYOS buscados por el slug de la URL: ningún
campo del formulario elige a quién o qué se afecta.
"""
from django.contrib import messages
from django.contrib.auth.hashers import check_password
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit

from empresas.models import Empresa

from . import compradores, derechos, enlace
from .views_comprador import (
    LIMITE_POR_IP, _pagina, clave_del_comprador,
)

MENSAJE_FALTA_CONFIRMAR_DESVINCULO = 'Marca la casilla para confirmar que quieres desvincular este negocio.'
MENSAJE_FALTA_CONFIRMAR_ELIMINAR = 'Marca la casilla para confirmar que quieres eliminar tu cuenta.'
MENSAJE_FALTA_CLAVE = 'Escribe tu contraseña actual para confirmar.'
MENSAJE_CLAVE_MALA = 'La contraseña no es correcta.'
NOMBRE_DEL_ARCHIVO = 'mis-datos-danstore.json'
LIMITE_ELIMINAR_POR_COMPRADOR = '20/h'  # propio de «eliminar»: se puede ajustar sin tocar el de «enlazar»


def _vinculo_propio(request, slug):
    """(comprador, empresa, vínculo vigente) de la sesión y el slug; 404 si no hay vínculo vigente. None si no hay sesión."""
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None:
        return None, None, None
    empresa = get_object_or_404(Empresa, slug=slug)  # a propósito sin exigir tienda abierta: los derechos no caducan
    vinculo = enlace.vinculo_activo(comprador, empresa)
    if vinculo is None:
        raise Http404('Página no encontrada')
    return comprador, empresa, vinculo


@never_cache
@require_http_methods(['GET', 'HEAD'])
def descargar(request):
    """Descarga (JSON adjunto) con SOLO los datos del comprador con sesión."""
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None:
        return redirect('comprador_ingresar')
    respuesta = JsonResponse(derechos.datos_del_comprador(comprador), json_dumps_params={'ensure_ascii': False, 'indent': 2})
    respuesta['Content-Disposition'] = f'attachment; filename="{NOMBRE_DEL_ARCHIVO}"'
    return respuesta


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def desenlazar(request, slug):
    """Desvincula un negocio (con confirmación). La cuenta y las ventas del negocio se conservan."""
    comprador, empresa, vinculo = _vinculo_propio(request, slug)
    if comprador is None:
        return redirect('comprador_ingresar')
    if request.method == 'POST':
        if request.POST.get('confirmo') == 'on':
            if enlace.revocar(comprador, vinculo):
                messages.success(request, f'Desvinculaste {empresa.nombre}. Ya no verás sus pedidos en tu cuenta.')
            else:  # otro envío u otra pestaña lo desvinculó antes: no se calla
                messages.info(request, 'Este negocio ya estaba desvinculado.')
            return redirect('comprador_cuenta')
        return _pagina(request, 'megasistema/comprador/desenlazar.html', empresa=empresa,
                       error=MENSAJE_FALTA_CONFIRMAR_DESVINCULO)
    return _pagina(request, 'megasistema/comprador/desenlazar.html', empresa=empresa, error=None)


@never_cache
@require_POST
def revocar_promociones(request, slug):
    """Retira las promociones y sorteos aceptados en un negocio vinculado (consentimiento del propio negocio)."""
    comprador, empresa, vinculo = _vinculo_propio(request, slug)
    if comprador is None:
        return redirect('comprador_ingresar')
    if enlace.revocar_promociones(comprador, vinculo):
        messages.success(request, f'Retiramos tus promociones y sorteos de {empresa.nombre}.')
    else:
        messages.info(request, f'No tienes promociones activas en {empresa.nombre}.')
    return redirect('comprador_cuenta')


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='megasistema.comprador_eliminar', key='ip', rate=LIMITE_POR_IP, method='POST', block=True)
@ratelimit(group='megasistema.comprador_eliminar_comprador', key=clave_del_comprador,
           rate=LIMITE_ELIMINAR_POR_COMPRADOR, method='POST', block=True)
def eliminar(request):
    """Elimina la cuenta global (anonimiza; las ventas y cuentas de los negocios se conservan).

    Exige la contraseña actual y la casilla de confirmación. Luego cierra solo la sesión del comprador.
    """
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None:
        return redirect('comprador_ingresar')
    error = None
    if request.method == 'POST':
        clave = request.POST.get('password', '')
        if not clave:
            error = MENSAJE_FALTA_CLAVE
        elif not check_password(clave, comprador.password):
            error = MENSAJE_CLAVE_MALA
        elif request.POST.get('confirmo') != 'on':
            error = MENSAJE_FALTA_CONFIRMAR_ELIMINAR
        else:
            derechos.eliminar_cuenta(comprador)
            compradores.cerrar_sesion(request)
            messages.success(request, 'Eliminamos tu cuenta. Si algún día vuelves, puedes crear una nueva.')
            return redirect('comprador_ingresar')
    return _pagina(request, 'megasistema/comprador/eliminar.html', error=error)
