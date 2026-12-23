"""Vistas públicas del pedido de la tienda (Sprint 1, T3: S2, S5, S10, S14).

- `pedido_crear`: POST con el carrito; responde JSON (el carrito de la tienda lo envía con fetch).
- `pedido_publico`: página del pedido, solo por el token UUID.
"""
import uuid

from django.db import IntegrityError, transaction
from django.contrib import messages
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.urls import reverse
from django_ratelimit.decorators import ratelimit

from decimal import Decimal

from clientes.cuentas import cuenta_de_la_sesion
from clientes.direcciones import MaximoDirecciones, crear_direccion
from clientes.registro import recordar_pedido_invitado
from empresas.models import AjustesTienda, CuentaBancaria, Empresa, ZonaEnvio
from empresas.modulos import tienda_abierta

from .forms_pedidos import (
    MAX_BYTES_COMPROBANTE, MENSAJE_IMAGEN_PESADA, ComprobanteForm, PedidoPublicoForm,
)
from .models import MENSAJE_DIRECCION_DOMICILIO, Venta
from .pedidos import (
    AccionRechazada, MAX_MOTIVO_CANCELACION, MENSAJE_RECLAMO_RECIBIDO, MENSAJE_MOTIVO_LARGO, ReclamoRechazado,
    aplicar_accion_pedido, cliente_puede_cancelar, cliente_puede_reclamar, crear_reclamo,
    MENSAJE_TIENDA_SUSPENDIDA, MENSAJE_TIENDA_SUSPENDIDA_COMPROBANTE, ComprobanteRechazado, PedidoRechazado,
    crear_pedido_tienda, error_de_anticipacion, estado_para_cliente, leer_cantidades, motivo_sin_comprobante,
    preparar_datos_de_cuenta, registrar_comprobante, ultimo_comprobante,
)

# S10: mismo límite (10 por minuto por IP) y misma caché `ratelimit` que las rutas públicas del Sprint 0.
# La IP sale de RATELIMIT_IP_META_KEY (tiendita_project.utils.obtener_ip_cliente), nunca de cabeceras a mano.
LIMITE_PEDIDOS_POR_IP = '10/m'
# T4: subir comprobantes tiene su propio grupo (contador aparte) con el mismo límite.
LIMITE_COMPROBANTES_POR_IP = '10/m'
# T1c: cancelar el pedido tiene su propio contador, con el mismo límite.
LIMITE_CANCELAR_POR_IP = '10/m'
# T1d: enviar un reclamo, igual.
LIMITE_RECLAMO_POR_IP = '10/m'
# Un envío con el cuerpo más grande que esto no puede traer un archivo de 5 MB: se corta sin leerlo.
# El margen cubre la cabecera multipart y el campo del monto.
MAX_BYTES_ENVIO_COMPROBANTE = MAX_BYTES_COMPROBANTE + 256 * 1024


def _rechazo(errores, status=400):
    return JsonResponse({'ok': False, 'errores': errores}, status=status)


MENSAJE_INGRESAR = 'Ingresa o crea tu cuenta para hacer el pedido.'


def _leer_clave_envio(post):
    """UUID que generó la tienda para este intento de compra, o None si falta o no es válido (el pedido se acepta igual)."""
    crudo = (post.get('clave_envio') or '').strip()
    try:
        return uuid.UUID(crudo) if len(crudo) <= 40 else None
    except ValueError:
        return None


def _pedido_con_clave(empresa, clave, cuenta):
    """El pedido de la tienda de ESTA empresa que ya se creó con esa clave (y para esa cuenta), o None."""
    if clave is None:
        return None
    return Venta.objects.filter(empresa=empresa, canal='tienda', token_envio=clave, cuenta_cliente=cuenta).first()


def _respuesta_pedido(request, venta, status, url_credenciales=''):
    """Respuesta JSON de un pedido recién creado (o repetido): la confirmación se queda en la página (sin WhatsApp).

    `url_credenciales` (R2c) solo viaja cuando el mega sistema pide ingresar con la cuenta que el negocio ya tenía.
    """
    empresa = venta.empresa
    respuesta = {
        'ok': True,
        'numero': venta.numero_factura,
        'url': reverse('pedido_publico', args=[empresa.slug, venta.token]),
        'estado': estado_para_cliente(venta),  # Pulido T2
    }
    if venta.cuenta_cliente_id is None:
        # Tienda T3c: el invitado puede guardar sus datos; solo este navegador (token en la sesión) liga el pedido.
        recordar_pedido_invitado(request, empresa, venta.token)
        respuesta['guardar_url'] = f"{reverse('tienda_registro', args=[empresa.slug])}?pedido={venta.token}"
    if url_credenciales:
        respuesta['url_credenciales'] = url_credenciales
    return JsonResponse(respuesta, status=status)


def _guardar_direccion(cuenta, limpio):
    """Guarda en la cuenta la dirección que el cliente escribió en el checkout (P2 T2, S2)."""
    try:
        crear_direccion(cuenta, limpio['alias'], limpio['direccion'], limpio['zona'], limpio['referencia'],
                        predeterminada=limpio['predeterminada'], latitud=limpio['latitud'], longitud=limpio['longitud'])
    except MaximoDirecciones:
        pass  # otra pestaña llenó el cupo justo ahora: el pedido sale igual, solo no se guarda la dirección


def _validar_entrega(empresa, ajustes, datos, zona_id):
    """Tienda T4a (S6): la entrega tiene que estar activa en la tienda; el domicilio cobra la tarifa de su zona.

    Completa `datos` con `envio` y `zona_envio` (solo de ESTA empresa y activa). Devuelve errores o {}.
    """
    tipo = datos['tipo_entrega']
    if tipo == 'retiro' and not ajustes.retiro_activo:
        return {'tipo_entrega': ['Esta tienda no tiene retiro en el local.']}
    if tipo == 'domicilio' and not ajustes.domicilio_activo:
        return {'tipo_entrega': ['Esta tienda no hace envíos a domicilio.']}
    datos['envio'], datos['zona_envio'] = Decimal('0'), None
    if tipo == 'domicilio':
        zona_id = str(zona_id)
        # Solo dígitos ASCII y un largo razonable: '²' o un número gigante no llegan a int() (verificación, 500).
        es_id = zona_id.isascii() and zona_id.isdecimal() and len(zona_id) <= 10
        zona = ZonaEnvio.activas_de(empresa).filter(pk=int(zona_id)).first() if es_id else None
        if zona is None:
            errores = {'zona': ['Elige tu zona de entrega.']}
            if not (datos.get('direccion_entrega') or '').strip():  # mismo aviso que Venta.clean()
                errores['direccion_entrega'] = [MENSAJE_DIRECCION_DOMICILIO]
            return errores
        datos['envio'], datos['zona_envio'] = zona.costo, zona
    return {}


@ratelimit(group='ventas.pedido_crear', key='ip', rate=LIMITE_PEDIDOS_POR_IP, method='POST', block=True)
@require_POST
def pedido_crear(request, slug):
    """Crea un pedido de la tienda pública (canal `tienda`, estado `pendiente_pago`) y responde JSON."""
    empresa = get_object_or_404(Empresa, slug=slug)
    if not tienda_abierta(empresa):  # desactivada, vencida, sin suscripción o sin el módulo tienda (Lote 3a)
        return _rechazo({'__all__': [MENSAJE_TIENDA_SUSPENDIDA]}, status=403)

    # Tienda T4a (S3): si la tienda pide cuenta, solo compra quien ingresó en ESTA tienda.
    ajustes = AjustesTienda.de(empresa)
    cuenta = cuenta_de_la_sesion(request, empresa)
    if ajustes.exige_cuenta and cuenta is None:
        return JsonResponse({'ok': False, 'errores': {'__all__': [MENSAJE_INGRESAR]},
                             'ingresar_url': reverse('tienda_ingresar', args=[empresa.slug])}, status=401)

    # Compra robusta T1a (S3): un envío repetido (doble toque, reintento) devuelve el pedido que ya se creó.
    clave = _leer_clave_envio(request.POST)
    repetido = _pedido_con_clave(empresa, clave, cuenta)
    if repetido is not None:
        return _respuesta_pedido(request, repetido, 200)

    # P2 T2 (S1-S3): con la cuenta de ESTA tienda no se piden nombre ni teléfono y la dirección y el horario se eligen.
    post, extra, errores_cuenta, nueva_direccion = (
        preparar_datos_de_cuenta(request.POST, cuenta, empresa) if cuenta is not None else (request.POST, {}, {}, None)
    )
    formulario = PedidoPublicoForm(post)
    cantidades, errores_carrito = leer_cantidades(request.POST)
    if not formulario.is_valid() or errores_carrito or errores_cuenta:
        errores = {campo: list(lista) for campo, lista in formulario.errors.items()}
        errores.update(errores_cuenta)
        if errores_carrito:
            errores['productos'] = errores_carrito
        return _rechazo(errores)

    datos = dict(formulario.cleaned_data, cuenta_cliente=cuenta, **extra)
    if cuenta is not None:
        anticipacion = error_de_anticipacion(datos.get('fecha_hora_entrega'))
        if anticipacion:
            return _rechazo({'fecha_hora_entrega': [anticipacion]})
    if cuenta is not None and not datos.get('cedula') and cuenta.cedula:
        datos['cedula'] = cuenta.cedula  # Tienda T8: la cédula de su cuenta de ESTA tienda
    errores_entrega = _validar_entrega(empresa, ajustes, datos, post.get('zona', ''))
    if errores_entrega:
        return _rechazo(errores_entrega)

    try:
        with transaction.atomic():  # si el pedido se rechaza, la dirección tampoco queda guardada
            # R2b (S9): el cupón se valida y se canjea en esta misma transacción; si algo falla, no se gasta.
            venta = crear_pedido_tienda(empresa, datos, cantidades, clave_envio=clave,
                                        cupon_id=request.POST.get('cupon'))
            if nueva_direccion is not None:
                _guardar_direccion(cuenta, nueva_direccion)
    except PedidoRechazado as rechazo:
        # Dos envíos a la vez con la misma clave: el segundo ve el cupón ya gastado por el pedido del primero.
        repetido = _pedido_con_clave(empresa, clave, cuenta) if 'cupon' in rechazo.errores else None
        if repetido is not None:
            return _respuesta_pedido(request, repetido, 200)
        return _rechazo(rechazo.errores)
    except IntegrityError:
        # Dos envíos con la misma clave a la vez: gana el primero que confirma y el otro recibe su pedido.
        repetido = _pedido_con_clave(empresa, clave, cuenta)
        if repetido is None:
            raise
        return _respuesta_pedido(request, repetido, 200)

    # R2c (L14): si el comprador entró con su cuenta global y marcó la casilla, se enlaza con el negocio. Nunca lanza.
    from megasistema import enlace
    resultado = enlace.enlazar_desde_pedido(request, venta)
    url_credenciales = resultado.url_credenciales if resultado.estado == enlace.REQUIERE_CREDENCIALES else ''
    return _respuesta_pedido(request, venta, 201, url_credenciales)


def _pedido_de_la_tienda(slug, token):
    """El pedido de la tienda `slug` con ese token UUID, o 404. Es la única puerta de entrada (S9)."""
    return get_object_or_404(
        Venta.objects.select_related('empresa'), token=token, empresa__slug=slug, canal='tienda',
    )


def _pagina_del_pedido(request, venta, errores_subida=(), monto_previo='', status=200):
    empresa = venta.empresa
    lineas = (
        venta.detalles.values('producto__nombre', 'precio_unitario')
        .annotate(cantidad=Count('id'), importe=Sum('precio_unitario'))
        .order_by('producto__nombre')
    )
    recibe_pagos = tienda_abierta(empresa)
    reclamo = venta.reclamos.first()  # el más reciente (Meta.ordering)
    paga_al_retirar = venta.metodo_pago == 'efectivo'
    context = {
        'empresa': empresa,
        'venta': venta,
        'estado_cliente': estado_para_cliente(venta),  # Tienda T4b
        'lineas': lineas,
        'paga_al_retirar': paga_al_retirar,
        'cuentas': CuentaBancaria.activas_de(empresa) if venta.metodo_pago == 'transferencia' and recibe_pagos else [],
        'recibe_pagos': recibe_pagos,
        # T1e (S1): el QR gratuito del negocio (Deuna, banco), solo de ESTA empresa y solo al pagar por transferencia.
        'qr_pago': (AjustesTienda.objects.filter(empresa=empresa).first() or AjustesTienda()).qr_pago
        if venta.metodo_pago == 'transferencia' and recibe_pagos else None,
        # T4: solo el último comprobante de ESTE pedido; la imagen no se muestra, solo su estado.
        'comprobante': None if paga_al_retirar else ultimo_comprobante(venta),
        'puede_subir': recibe_pagos and motivo_sin_comprobante(venta) is None,
        'puede_cancelar': cliente_puede_cancelar(venta),
        'reclamo': reclamo,
        'puede_reclamar': cliente_puede_reclamar(venta) and (reclamo is None or reclamo.atendido),
        'errores_subida': list(errores_subida),
        'monto_previo': monto_previo,
    }
    return render(request, 'ventas/pedido_publico.html', context, status=status)


@never_cache
def pedido_publico(request, slug, token):
    """Página del pedido: se entra solo con el token UUID de un pedido de la tienda de ESTA empresa."""
    return _pagina_del_pedido(request, _pedido_de_la_tienda(slug, token))


@never_cache
@ratelimit(group='ventas.comprobante_subir', key='ip', rate=LIMITE_COMPROBANTES_POR_IP, method='POST', block=True)
@require_POST
def comprobante_subir(request, slug, token):
    """Recibe la foto del comprobante de un pedido por transferencia (S5, S6, S9, S10).

    Éxito: crea un `ComprobantePago` pendiente, el pedido sigue en `pendiente_pago` y se vuelve a la página
    del pedido (302). Error: la misma página con el mensaje (400, o 403 si la tienda está suspendida) y sin
    guardar nada.
    """
    venta = _pedido_de_la_tienda(slug, token)
    if not tienda_abierta(venta.empresa):
        return _pagina_del_pedido(request, venta, [MENSAJE_TIENDA_SUSPENDIDA_COMPROBANTE], status=403)
    motivo = motivo_sin_comprobante(venta)
    if motivo:
        return _pagina_del_pedido(request, venta, [motivo], status=400)
    try:
        largo = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        largo = 0
    if largo > MAX_BYTES_ENVIO_COMPROBANTE:
        return _pagina_del_pedido(request, venta, [MENSAJE_IMAGEN_PESADA], status=400)

    formulario = ComprobanteForm(request.POST, request.FILES)
    if not formulario.is_valid():
        monto = request.POST.get('monto_declarado', '')[:20]
        return _pagina_del_pedido(request, venta, formulario.mensajes(), monto_previo=monto, status=400)
    try:
        registrar_comprobante(venta, formulario.cleaned_data['imagen'], formulario.cleaned_data['monto_declarado'])
    except ComprobanteRechazado as rechazo:
        return _pagina_del_pedido(request, venta, [rechazo.mensaje], status=400)
    return redirect('pedido_publico', slug=venta.empresa.slug, token=venta.token)


@never_cache
@ratelimit(group='ventas.pedido_cancelar', key='ip', rate=LIMITE_CANCELAR_POR_IP, method='POST', block=True)
@require_POST
def pedido_cancelar_cliente(request, slug, token):
    """El cliente cancela su pedido mientras el negocio no lo haya confirmado (T1c, S3).

    Reutiliza la acción `cancelar` del panel (misma tabla de transiciones, bloqueos y auditoría) con actor «cliente».
    Siempre vuelve a la página del pedido (302) con un aviso; si el pedido ya no se puede cancelar no cambia nada.
    """
    venta = _pedido_de_la_tienda(slug, token)
    destino = redirect('pedido_publico', slug=venta.empresa.slug, token=venta.token)
    motivo = ' '.join((request.POST.get('motivo') or '').split())
    if len(motivo) > MAX_MOTIVO_CANCELACION:
        messages.error(request, MENSAJE_MOTIVO_LARGO)
        return destino
    try:
        aplicar_accion_pedido(
            venta.empresa, venta.pk, 'cancelar', None, estado_actual=venta.estado, actor='cliente', motivo=motivo,
        )
    except AccionRechazada as rechazo:
        messages.error(request, rechazo.mensaje)
    else:
        messages.success(request, 'Tu pedido fue cancelado.')
    return destino


@never_cache
@ratelimit(group='ventas.pedido_reclamo', key='ip', rate=LIMITE_RECLAMO_POR_IP, method='POST', block=True)
@require_POST
def pedido_reclamo_enviar(request, slug, token):
    """El cliente envía un reclamo corto sobre su pedido entregado o cancelado (T1d, S3).

    Siempre vuelve a la página del pedido (302) con un aviso; un reclamo rechazado no guarda nada.
    """
    venta = _pedido_de_la_tienda(slug, token)
    try:
        crear_reclamo(venta, request.POST.get('texto', ''))
    except ReclamoRechazado as rechazo:
        messages.error(request, rechazo.mensaje)
    else:
        messages.success(request, MENSAJE_RECLAMO_RECIBIDO)
    return redirect('pedido_publico', slug=venta.empresa.slug, token=venta.token)
