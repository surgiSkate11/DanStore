"""Panel de pedidos del dueño (Sprint 1, T5: S7, S8, S9, S14).

Mismo patrón de protección que las vistas de ventas: `login_required` + `requiere_modulo('ventas', ...)`
(ver para mirar, editar para actuar) y la empresa siempre sale de `request.empresa`, nunca del POST.
Las reglas de cada acción viven en `ventas/pedidos.py`; aquí solo se arma la pantalla y se muestra el resultado.
"""
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Prefetch
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from cupones.models import Cupon
from empresas.mixins import requiere_modulo

from .models import CANALES_PEDIDO, Venta
from .pedidos import (
    AccionRechazada, ReclamoRechazado, TRANSICIONES_PEDIDO, acciones_disponibles, alternar_reclamo, aplicar_accion_pedido,
)

# Etiqueta, estilo de Bootstrap y confirmación previa (acciones que no se pueden deshacer con un toque).
ETIQUETAS_ACCION = {
    'confirmar_pago': ('Confirmar pago', 'btn-success', ''),
    'rechazar_pago': ('Rechazar pago', 'btn-outline-danger', '¿Rechazar este comprobante? El cliente podrá subir otro.'),
    'aceptar_efectivo': ('Aceptar pedido', 'btn-success', ''),
    'avanzar': ('Avanzar', 'btn-primary', ''),
    'despachar': ('Enviar: en camino', 'btn-primary', ''),
    'cancelar': ('Cancelar pedido', 'btn-outline-secondary', '¿Cancelar este pedido? Si ya se descontó el stock, se devuelve.'),
}
ETIQUETA_AVANCE = {
    'pagado': 'Pasar a preparación',
    'en_preparacion': 'Marcar como listo',
    'listo': 'Marcar como entregado',
    'en_camino': 'Marcar como entregado',
}
ESTADOS_ACTIVOS = ('pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'en_camino')
FILTROS = ESTADOS_ACTIVOS + ('completada', 'anulada', 'reclamos')
MAX_PEDIDOS_EN_PANEL = 100


def _filtro_de(valor):
    """'activos' (por defecto), 'todos' o un estado; cualquier otro valor se ignora."""
    return valor if valor in FILTROS + ('todos', 'activos') else 'activos'


@login_required
@requiere_modulo('ventas', accion='ver')
@never_cache
def panel_pedidos(request):
    """Pedidos de la tienda y de WhatsApp de la empresa, con el último comprobante de cada uno."""
    empresa = getattr(request, 'empresa', None)
    base = Venta.objects.filter(empresa=empresa, canal__in=CANALES_PEDIDO)
    filtro = _filtro_de(request.GET.get('estado'))

    consulta = base
    if filtro == 'activos':
        consulta = base.filter(estado__in=ESTADOS_ACTIVOS)
    elif filtro == 'reclamos':  # T1d: pedidos con un reclamo sin atender, sea cual sea su estado
        consulta = base.filter(reclamos__atendido=False)
    elif filtro != 'todos':
        consulta = base.filter(estado=filtro)
    pedidos = list(
        consulta.select_related('cliente')
        .prefetch_related(
            'comprobantes', 'detalles__producto', 'reclamos',
            # El cupón canjeado en línea: solo los de ESTA empresa, aunque otro apuntara al pedido.
            Prefetch('cupones_canjeados', queryset=Cupon.objects.filter(empresa=empresa).prefetch_related('productos'),
                     to_attr='cupones_aplicados'),
        )
        .order_by('-creado_en', '-id')[:MAX_PEDIDOS_EN_PANEL]
    )

    for venta in pedidos:
        # `comprobantes` ya viene ordenado del más reciente al más viejo (Meta.ordering): es ultimo_comprobante().
        comprobantes = list(venta.comprobantes.all())
        venta.comprobante = comprobantes[0] if comprobantes else None
        unidades = Counter(d.producto.nombre for d in venta.detalles.all())
        venta.reclamos_lista = list(venta.reclamos.all())
        venta.productos_resumen = [{'nombre': n, 'cantidad': c} for n, c in sorted(unidades.items())]
        venta.acciones = []
        for codigo in acciones_disponibles(venta, venta.comprobante):
            etiqueta, estilo, confirmacion = ETIQUETAS_ACCION[codigo]
            if codigo == 'avanzar':
                etiqueta = ETIQUETA_AVANCE[venta.estado]
            usa_comprobante = TRANSICIONES_PEDIDO[(codigo, venta.estado)].comprobante_a is not None
            venta.acciones.append({
                'codigo': codigo, 'etiqueta': etiqueta, 'estilo': estilo, 'confirmacion': confirmacion,
                'usa_comprobante': usa_comprobante,
            })

    cuentas = dict(base.values_list('estado').annotate(n=Count('id')))
    nombres = dict(Venta.ESTADO_CHOICES)
    con_reclamo = base.filter(reclamos__atendido=False).count()
    pestanas = [('activos', 'Activos', sum(cuentas.get(e, 0) for e in ESTADOS_ACTIVOS))]
    pestanas += [(e, nombres[e], cuentas.get(e, 0)) for e in FILTROS if e != 'reclamos']
    if con_reclamo or filtro == 'reclamos':
        pestanas.append(('reclamos', 'Reclamos', con_reclamo))
    pestanas.append(('todos', 'Todos', sum(cuentas.values())))

    return render(request, 'ventas/panel_pedidos.html', {
        'pedidos': pedidos,
        'filtro': filtro,
        'pestanas': pestanas,
        'limite': MAX_PEDIDOS_EN_PANEL,
    })


@login_required
@requiere_modulo('ventas', accion='editar')
@require_POST
def panel_pedido_accion(request, venta_id, accion):
    """Confirma, rechaza, acepta, avanza o cancela un pedido de ESTA empresa (404 si es de otra)."""
    empresa = getattr(request, 'empresa', None)
    try:
        # El estado y el comprobante que el dueño tenía en pantalla: si ya cambiaron, no se hace nada.
        mensaje = aplicar_accion_pedido(
            empresa, venta_id, accion, request.user,
            estado_actual=request.POST.get('estado_actual'), comprobante_id=request.POST.get('comprobante_id'),
        )
    except AccionRechazada as rechazo:
        messages.error(request, rechazo.mensaje)
    else:
        messages.success(request, mensaje)
    # El filtro que el dueño tenía abierto vuelve a mostrarse; un valor desconocido se ignora.
    filtro = request.POST.get('filtro')
    if filtro in FILTROS + ('todos',):
        return redirect(f"{reverse('panel_pedidos')}?estado={filtro}")
    return redirect('panel_pedidos')


@login_required
@requiere_modulo('ventas', accion='editar')
@require_POST
def panel_reclamo_alternar(request, reclamo_id):
    """Marca como atendido (o reabre) un reclamo de ESTA empresa (404 si es de otra) (T1d)."""
    empresa = getattr(request, 'empresa', None)
    try:
        messages.success(request, alternar_reclamo(empresa, reclamo_id, request.user))
    except ReclamoRechazado as rechazo:
        messages.error(request, rechazo.mensaje)
    filtro = request.POST.get('filtro')
    if filtro in FILTROS + ('todos',):
        return redirect(f"{reverse('panel_pedidos')}?estado={filtro}")
    return redirect('panel_pedidos')
