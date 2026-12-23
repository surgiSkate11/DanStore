"""Descarga de los datos de la cuenta de la tienda (Tienda T4d, S4, LOPDP)."""
import json

from django.http import HttpResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache

from . import privacidad
from .cuentas import cuenta_de_la_sesion
from .views_tienda import _tienda


@never_cache
def tienda_mis_datos(request, slug):
    """JSON con la cuenta, sus consentimientos y sus pedidos de ESTA tienda. Solo con sesión de la misma tienda."""
    empresa = _tienda(slug)
    cuenta = cuenta_de_la_sesion(request, empresa)
    if cuenta is None:
        return redirect('tienda_ingresar', slug=empresa.slug)
    privacidad.registrar_descarga(cuenta)
    cuerpo = json.dumps(privacidad.exportar_datos(cuenta), ensure_ascii=False, indent=2)
    respuesta = HttpResponse(cuerpo, content_type='application/json; charset=utf-8')
    respuesta['Content-Disposition'] = f'attachment; filename="mis-datos-{empresa.slug}.json"'
    return respuesta
