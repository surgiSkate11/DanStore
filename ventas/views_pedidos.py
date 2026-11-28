"""Vistas públicas del pedido de la tienda (Sprint 1, T3: S2, S5, S10, S14).

- `pedido_crear`: POST con el carrito; responde JSON (el carrito de la tienda lo envía con fetch).
- `pedido_publico`: página del pedido, solo por el token UUID.
"""
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.urls import reverse
from django_ratelimit.decorators import ratelimit

from empresas.models import CuentaBancaria, Empresa

from .forms_pedidos import PedidoPublicoForm
from .models import Venta
from .pedidos import (
    MENSAJE_TIENDA_SUSPENDIDA, PedidoRechazado, crear_pedido_tienda, leer_cantidades,
)

# S10: mismo límite (10 por minuto por IP) y misma caché `ratelimit` que las rutas públicas del Sprint 0.
# La IP sale de RATELIMIT_IP_META_KEY (tiendita_project.utils.obtener_ip_cliente), nunca de cabeceras a mano.
LIMITE_PEDIDOS_POR_IP = '10/m'


def _rechazo(errores, status=400):
    return JsonResponse({'ok': False, 'errores': errores}, status=status)


@ratelimit(group='ventas.pedido_crear', key='ip', rate=LIMITE_PEDIDOS_POR_IP, method='POST', block=True)
@require_POST
def pedido_crear(request, slug):
    """Crea un pedido de la tienda pública (canal `tienda`, estado `pendiente_pago`) y responde JSON."""
    empresa = get_object_or_404(Empresa, slug=slug)
    if not empresa.acceso_activo:  # desactivada, vencida o sin suscripción: igual que tienda_publica
        return _rechazo({'__all__': [MENSAJE_TIENDA_SUSPENDIDA]}, status=403)

    formulario = PedidoPublicoForm(request.POST)
    cantidades, errores_carrito = leer_cantidades(request.POST)
    if not formulario.is_valid() or errores_carrito:
        errores = {campo: list(lista) for campo, lista in formulario.errors.items()}
        if errores_carrito:
            errores['productos'] = errores_carrito
        return _rechazo(errores)

    try:
        venta = crear_pedido_tienda(empresa, formulario.cleaned_data, cantidades)
    except PedidoRechazado as rechazo:
        return _rechazo(rechazo.errores)

    return JsonResponse({
        'ok': True,
        'numero': venta.numero_factura,
        'url': reverse('pedido_publico', args=[empresa.slug, venta.token]),
    }, status=201)


@never_cache
def pedido_publico(request, slug, token):
    """Página del pedido: se entra solo con el token UUID de un pedido de la tienda de ESTA empresa."""
    venta = get_object_or_404(
        Venta.objects.select_related('empresa'), token=token, empresa__slug=slug, canal='tienda',
    )
    empresa = venta.empresa
    lineas = (
        venta.detalles.values('producto__nombre', 'precio_unitario')
        .annotate(cantidad=Count('id'), importe=Sum('precio_unitario'))
        .order_by('producto__nombre')
    )
    recibe_pagos = empresa.acceso_activo
    context = {
        'empresa': empresa,
        'venta': venta,
        'lineas': lineas,
        'paga_al_retirar': venta.metodo_pago == 'efectivo',
        'cuentas': CuentaBancaria.activas_de(empresa) if venta.metodo_pago == 'transferencia' and recibe_pagos else [],
        'recibe_pagos': recibe_pagos,
    }
    return render(request, 'ventas/pedido_publico.html', context)
