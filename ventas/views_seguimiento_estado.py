"""Estado de un pedido de la tienda por su token, en JSON (P2 T4: S5).

Lo consulta la página de seguimiento cada 20 s para actualizarse sin recargar. Es público (el token UUID es la
única puerta, igual que la página) y solo dice el estado y las fechas del pedido: nada del cliente ni del detalle.
"""
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import Venta
from .pedidos import estado_para_cliente

# Estados de los que el pedido ya no sale: la página deja de consultar.
ESTADOS_FINALES = ('completada', 'anulada')


@never_cache
@require_GET
def pedido_estado(request, slug, token):
    pedido = get_object_or_404(Venta, token=token, empresa__slug=slug, canal='tienda')
    return JsonResponse({
        'ok': True,
        'estado': pedido.estado,
        'estado_texto': estado_para_cliente(pedido),
        'final': pedido.estado in ESTADOS_FINALES,
        'creado_en': pedido.creado_en.isoformat(),
        'actualizado_en': pedido.actualizado_en.isoformat(),
    })
