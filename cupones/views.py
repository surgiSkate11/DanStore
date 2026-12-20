"""Pantalla «Canjear cupón» del panel (referidos R0b, S9, S12).

La ve quien puede crear ventas (el cajero): canjea, pero no ve el programa de referidos ni la gestión de
cupones. Toda validación ocurre en el servidor, siempre dentro de la empresa del usuario.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django_ratelimit.decorators import ratelimit

from empresas.mixins import requiere_modulo

from .models import Cupon
from .servicio import CuponError, canjear_en_caja

CANJES_RECIENTES = 10
LIMITE_CANJES_POR_MINUTO = '30/m'


@login_required
@requiere_modulo('ventas', accion='crear')
@ratelimit(group='cupones.canje', key='user', rate=LIMITE_CANJES_POR_MINUTO, method='POST', block=True)
def canjear_cupon(request):
    empresa = request.empresa
    if request.method == 'POST':
        try:
            canje = canjear_en_caja(empresa, request.POST.get('codigo', ''), request.user)
        except CuponError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f'Cupón canjeado. {canje.resumen}')
        return redirect('canjear_cupon')
    recientes = (Cupon.objects.filter(empresa=empresa, estado='canjeado', canal_canje='caja')
                 .select_related('cuenta', 'canjeado_por').order_by('-canjeado_en')[:CANJES_RECIENTES])
    return render(request, 'cupones/canjear.html', {'recientes': recientes})
