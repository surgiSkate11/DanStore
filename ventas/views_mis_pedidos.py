"""«Mis pedidos» de la tienda online y datos para «Volver a pedir» (P2 T3: S4).

Solo el cliente que ingresó en ESTA tienda ve sus propios pedidos de esa tienda. `volver_a_pedir` solo
responde con datos (no toca el carrito, el stock ni el pedido); el carrito lo rellena la página de la tienda.
"""
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from clientes.cuentas import cuenta_de_la_sesion
from clientes.views_direcciones import con_cuenta
from clientes.views_tienda import _tienda
from productos.models import Producto

from .models import DetalleVenta, Venta
from .pedidos import estado_para_cliente

MAX_PEDIDOS_EN_LISTA = 50
MENSAJE_INGRESAR_PARA_VOLVER_A_PEDIR = 'Ingresa para volver a pedir.'
MOTIVO_NO_DISPONIBLE = 'Ya no está disponible.'
MOTIVO_AGOTADO = 'Está agotado.'
MOTIVO_SIN_PRECIO = 'Ya no se puede pedir en línea.'


def _pedidos_de_la_cuenta(empresa, cuenta):
    """Pedidos de la tienda de ESTA cuenta en ESTA empresa: la única consulta de «Mis pedidos»."""
    return Venta.objects.filter(empresa=empresa, cuenta_cliente=cuenta, canal='tienda')


@con_cuenta
def mis_pedidos(request, empresa, cuenta):
    pedidos = list(_pedidos_de_la_cuenta(empresa, cuenta).order_by('-creado_en', '-id')[:MAX_PEDIDOS_EN_LISTA])
    for pedido in pedidos:
        pedido.estado_cliente = estado_para_cliente(pedido)
        pedido.url_seguimiento = reverse('pedido_publico', args=[empresa.slug, pedido.token])
        pedido.url_volver_a_pedir = reverse('tienda_volver_a_pedir', args=[empresa.slug, pedido.token])
    return render(request, 'ventas/tienda_mis_pedidos.html',
                  {'empresa': empresa, 'cuenta': cuenta, 'pedidos': pedidos, 'maximo': MAX_PEDIDOS_EN_LISTA})


def _unidades(cantidad):
    return 'unidad' if cantidad == 1 else 'unidades'


def _motivo_no_disponible(producto):
    """Por qué un producto ya no se puede pedir, o None si sí (mismas reglas que `crear_pedido_tienda`)."""
    if producto.estado != 'disponible':
        return MOTIVO_NO_DISPONIBLE
    if (producto.precio or 0) <= 0:
        return MOTIVO_SIN_PRECIO
    if producto.stock <= 0:
        return MOTIVO_AGOTADO
    return None


@never_cache
@require_GET
def volver_a_pedir(request, slug, token):
    """JSON con lo que se puede volver a pedir de uno de MIS pedidos y lo que ya no, con precios y stock de hoy."""
    empresa = _tienda(slug)
    cuenta = cuenta_de_la_sesion(request, empresa)
    if cuenta is None:
        return JsonResponse({'ok': False, 'errores': {'__all__': [MENSAJE_INGRESAR_PARA_VOLVER_A_PEDIR]},
                             'ingresar_url': reverse('tienda_ingresar', args=[empresa.slug])}, status=401)
    pedido = get_object_or_404(_pedidos_de_la_cuenta(empresa, cuenta), token=token)

    pedidas = {}  # producto_id -> unidades pedidas (cada unidad es una fila de detalle)
    for producto_id in DetalleVenta.objects.filter(venta=pedido).order_by('producto_id').values_list(
            'producto_id', flat=True):
        pedidas[producto_id] = pedidas.get(producto_id, 0) + 1
    productos = Producto.objects.in_bulk(pedidas, field_name='id')
    productos = {pk: p for pk, p in productos.items() if p.empresa_id == empresa.pk}

    disponibles, no_disponibles, avisos = [], [], []
    for producto_id, pedidas_unidades in pedidas.items():
        producto = productos.get(producto_id)
        if producto is None:
            continue
        motivo = _motivo_no_disponible(producto)
        if motivo:
            no_disponibles.append({'producto_id': producto.pk, 'nombre': producto.nombre, 'motivo': motivo})
            avisos.append(f'«{producto.nombre}»: {motivo}')
            continue
        cantidad = min(pedidas_unidades, producto.stock)
        if cantidad < pedidas_unidades:
            verbo = 'Solo queda' if producto.stock == 1 else 'Solo quedan'
            avisos.append(f'{verbo} {producto.stock} {_unidades(producto.stock)} de «{producto.nombre}»; '
                          f'pediste {pedidas_unidades}.')
        disponibles.append({'producto_id': producto.pk, 'nombre': producto.nombre, 'precio': str(producto.precio),
                            'cantidad': cantidad, 'stock': producto.stock})
    return JsonResponse({'ok': True, 'numero': pedido.numero_factura, 'disponibles': disponibles,
                         'no_disponibles': no_disponibles, 'avisos': avisos})
