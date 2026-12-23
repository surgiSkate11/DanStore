"""Creación de pedidos de la tienda pública (Sprint 1, T3: S2, S4, S14, S15).

Toda la lógica del pedido vive aquí para que la reutilicen la vista pública, la subida del
comprobante (T4), la confirmación del dueño (T5) y el aviso por WhatsApp (T7).

Reglas que este módulo no reescribe y reutiliza:
- precios e IVA: `Venta.calcular_total()` (IVA al final, porcentaje guardado en la venta);
- número de factura: `Venta.save()` (el mismo generador del mostrador);
- reglas de domicilio, efectivo y fecha/hora de entrega: `Venta.clean()` vía `full_clean()`.
"""
from collections import Counter, namedtuple
from datetime import timedelta
from decimal import Decimal
from urllib.parse import quote

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone

from asistente.avisos import programar_aviso_pedido_pagado
from cupones import servicio as cupones_servicio
from referidos import servicio as referidos_servicio

from .auditoria import auditar
from clientes.direcciones import MENSAJE_MAXIMO, direccion_de_la_cuenta
from clientes.forms_tienda import DireccionEntregaForm
from clientes.models import Cliente, DireccionEntrega
from empresas.models import ZonaEnvio
from productos.models import Producto
from ventas.models import (
    CANALES_PEDIDO, CONSUMIDOR_FINAL_SRI, MAX_TEXTO_RECLAMO, ComprobantePago, ConfiguracionFactura, DetalleVenta,
    ReclamoPedido, Venta, solo_nueves, validar_tope_consumidor_final,
)

# Cada unidad es una fila de DetalleVenta (L3): se limita el pedido para que un solo envío no cree miles de filas.
MAX_UNIDADES_POR_PEDIDO = 100
MENSAJE_SIN_PRODUCTOS = 'Agrega al menos un producto al pedido.'
MENSAJE_PRODUCTO_NO_DISPONIBLE = 'Uno de los productos del carrito ya no está disponible.'
MENSAJE_TIENDA_SUSPENDIDA = 'Esta tienda no está recibiendo pedidos por ahora.'
MENSAJE_DEMASIADAS_UNIDADES = f'El pedido no puede tener más de {MAX_UNIDADES_POR_PEDIDO} unidades en total.'
# Más de 9 dígitos no puede ser un id real ni una cantidad válida; se descarta antes de int() (límite de
# conversión de Python para cadenas enormes) y antes de la consulta (desbordamiento del entero de la base).
MAX_DIGITOS = 9


class PedidoRechazado(Exception):
    """El pedido no se pudo crear. `errores` es {campo: [mensajes]} (`__all__` para errores generales)."""

    def __init__(self, errores):
        super().__init__(errores)
        self.errores = errores


def enlace_whatsapp_pedido(venta, url_pedido):
    """Enlace `wa.me` para que el cliente avise al negocio de su pedido (S12), o '' si no hay número.

    Pulido T2 (S3, decisión del dueño): el pedido se hace solo desde la página; las vistas públicas ya NO exponen
    este enlace al cliente. La función se conserva (con su prueba) por si el negocio vuelve a usarla.

    El número es solo el de `venta.empresa` (nunca otro) y se reduce a dígitos, como pide wa.me. `url_pedido`
    debe ser absoluta. El pedido ya está guardado: el aviso es opcional y no cambia nada en el servidor.
    """
    numero = ''.join(c for c in (venta.empresa.telefono_whatsapp or '') if c.isdigit())
    if not numero:
        return ''
    lineas = [f'¡Hola! Acabo de hacer el pedido {venta.numero_factura} en {venta.empresa.nombre}.']
    if venta.envio and venta.zona_envio_id:
        lineas.append(f'Envío: ${venta.envio} ({venta.zona_envio.nombre})')
    lineas.append(f'Total: ${venta.total}')
    lineas.append(f'Puedes ver los detalles aquí: {url_pedido}')
    mensaje = '\n'.join(lineas)
    return f'https://wa.me/{numero}?text={quote(mensaje, safe="")}'


def porcentaje_iva_tienda(empresa):
    """Porcentaje de IVA que la tienda muestra como estimado; el servidor siempre recalcula.

    Lee la configuración sin crearla (es una página pública que solo consulta). Si el negocio aún no
    tiene configuración usa el mismo valor por defecto que `ConfiguracionFactura`.
    """
    porcentaje = ConfiguracionFactura.objects.filter(empresa=empresa).values_list('porcentaje_iva', flat=True).first()
    if porcentaje is None:
        porcentaje = ConfiguracionFactura._meta.get_field('porcentaje_iva').default
    return Decimal(str(porcentaje))


def leer_cantidades(datos):
    """Lee `cantidad_<id>` del POST → ({producto_id: cantidad}, [errores]). No toca la base de datos.

    Solo se aceptan ids y cantidades enteras positivas; los precios que mande el navegador no se leen.
    """
    cantidades, errores = {}, []
    for clave, valor in datos.items():
        if not clave.startswith('cantidad_'):
            continue
        identificador = clave[len('cantidad_'):]
        valor = (valor or '').strip()
        if not (identificador.isascii() and identificador.isdigit() and valor.isascii() and valor.isdigit()):
            errores.append('Revisa las cantidades del carrito: deben ser números enteros mayores a cero.')
            continue
        if len(identificador) > MAX_DIGITOS:
            errores.append(MENSAJE_PRODUCTO_NO_DISPONIBLE)
            continue
        if len(valor) > MAX_DIGITOS:
            errores.append(MENSAJE_DEMASIADAS_UNIDADES)
            continue
        if int(valor) <= 0:
            errores.append('Revisa las cantidades del carrito: deben ser números enteros mayores a cero.')
            continue
        cantidades[int(identificador)] = int(valor)
    if not cantidades and not errores:
        errores.append(MENSAJE_SIN_PRODUCTOS)
    if sum(cantidades.values()) > MAX_UNIDADES_POR_PEDIDO:
        errores.append(MENSAJE_DEMASIADAS_UNIDADES)
    return cantidades, list(dict.fromkeys(errores))


def _productos_del_pedido(empresa, cantidades):
    """Productos de ESTA empresa con su cantidad; valida existencia, disponibilidad y stock (sin descontar)."""
    productos = {p.id: p for p in Producto.objects.filter(pk__in=cantidades, empresa=empresa)}
    errores = []
    if len(productos) != len(cantidades):
        # Mismo mensaje para un id inexistente y para el de otra empresa: no se revela que existe.
        errores.append(MENSAJE_PRODUCTO_NO_DISPONIBLE)
    for producto_id, producto in sorted(productos.items()):
        cantidad = cantidades[producto_id]
        if producto.estado != 'disponible':
            errores.append(f'El producto "{producto.nombre}" ya no está disponible.')
        elif (producto.precio or 0) <= 0:
            # Un producto sin precio no se vende por la tienda: el pedido saldría en $0.00.
            errores.append(f'El producto "{producto.nombre}" no se puede pedir en línea porque no tiene precio.')
        elif producto.stock <= 0:
            errores.append(f'El producto "{producto.nombre}" está agotado.')
        elif cantidad > producto.stock:
            unidades = 'unidad' if producto.stock == 1 else 'unidades'
            errores.append(f'Solo quedan {producto.stock} {unidades} de "{producto.nombre}".')
    if errores:
        raise PedidoRechazado({'productos': errores})
    return productos


def _cliente_del_pedido(empresa, config, cedula, nombre, telefono):
    """Cliente de la venta según S4. Un cliente que ya existe nunca se modifica.

    - sin cédula: el consumidor final de la configuración (una sola fila para todas las empresas);
    - cédula que ya existe en ESTA empresa: se usa, sin tocar sus datos;
    - cédula de otra empresa: no se vincula (aislamiento); se usa el consumidor final y la venta guarda la cédula;
    - cédula nueva: se crea con el nombre y teléfono del pedido y se vincula.
    """
    if cedula and solo_nueves(cedula):
        # Verificación: los nueves son el consumidor final compartido; nunca se crea ni renombra con datos del pedido.
        cliente = _consumidor_final(config)
    elif cedula:
        cliente, creado = Cliente.objects.get_or_create(
            ruc_cedula=cedula, defaults={'nombre': nombre, 'telefono': telefono},
        )
        if not creado and not cliente.empresas.filter(pk=empresa.pk).exists():
            # Revisión GGA (aislamiento): la ficha es de otra empresa; no se vincula ni se usa (igual que el
            # mostrador). La venta conserva la cédula y los datos que escribió el cliente para la factura.
            cliente = _consumidor_final(config)
    else:
        cliente = _consumidor_final(config)
    cliente.empresas.add(empresa)
    return cliente


def _consumidor_final(config):
    cliente, _ = Cliente.objects.get_or_create(
        ruc_cedula=(config.id_consumidor_final or CONSUMIDOR_FINAL_SRI).strip() or CONSUMIDOR_FINAL_SRI,
        defaults={'nombre': (config.texto_consumidor_final or 'CONSUMIDOR FINAL').strip() or 'CONSUMIDOR FINAL'},
    )
    return cliente


def _errores_de_validacion(error):
    if hasattr(error, 'message_dict'):
        return {campo: list(mensajes) for campo, mensajes in error.message_dict.items()}
    return {'__all__': list(error.messages)}


# ── Checkout con la cuenta de la tienda (P2 T2: S1, S2, S3) ──────────────────────────────────────────
MAX_DIAS_PROGRAMADA = 14
MENSAJE_ENTREGA_LEJANA = f'Solo puedes programar la entrega con hasta {MAX_DIAS_PROGRAMADA} días de anticipación.'
MENSAJE_ELEGIR_CUANDO = 'Elige «Lo antes posible» o programa tu entrega.'
MENSAJE_DIRECCION_AJENA = 'Elige una de tus direcciones guardadas o escribe una nueva.'
MENSAJE_ZONA_DE_LA_DIRECCION = 'La zona de esa dirección ya no está disponible. Edítala en «Mis direcciones» o elige otra.'
VALORES_SI = ('1', 'on', 'true', 'True')

DatosDeCuenta = namedtuple('DatosDeCuenta', 'post extra errores nueva_direccion')


def _es_id(valor):
    """Solo dígitos ASCII y un largo razonable: '²' o un número gigante no llegan a int() ni a la base."""
    return valor.isascii() and valor.isdecimal() and len(valor) <= MAX_DIGITOS


def texto_de_entrega(direccion, referencia='', latitud=None, longitud=None):
    """Texto que se guarda en `Venta.direccion_entrega`: la dirección y, si las hay, la referencia y la ubicación."""
    lineas = [(direccion or '').strip()]
    if (referencia or '').strip():
        lineas.append(f'Referencia: {referencia.strip()}')
    if latitud is not None and longitud is not None:
        lineas.append(f'Ubicación: {latitud}, {longitud}')
    return '\n'.join(lineas)


def error_de_anticipacion(fecha):
    """Mensaje si la entrega programada está más allá de `MAX_DIAS_PROGRAMADA` días desde hoy; None si no."""
    if fecha is not None and timezone.localtime(fecha).date() > timezone.localdate() + timedelta(days=MAX_DIAS_PROGRAMADA):
        return MENSAJE_ENTREGA_LEJANA
    return None


def preparar_datos_de_cuenta(post, cuenta, empresa):
    """Completa el envío del checkout de quien ingresó con su cuenta de ESTA tienda.

    - nombre y teléfono salen de la cuenta (solo se acepta un teléfono escrito si la cuenta no tiene);
    - entrega: `entrega_cuando` = `ahora` (por defecto, o `programada` si llegó una fecha) o `programada`;
    - domicilio: `direccion_id` elige una dirección de la cuenta; sin ella, la dirección escrita se valida con
      `DireccionEntregaForm` y, con `guardar_direccion`, se guarda en la cuenta al crear el pedido.
    Devuelve `DatosDeCuenta(post, extra, errores, nueva_direccion)`: el POST ya completo, los datos extra del
    pedido, los errores propios ({campo: [mensajes]}) y la dirección por guardar (o None).
    """
    datos, extra, errores, nueva = post.copy(), {}, {}, None
    datos['nombre'] = cuenta.nombre
    if cuenta.telefono:
        datos['telefono'] = cuenta.telefono

    fecha = (datos.get('fecha_hora_entrega') or '').strip()
    cuando = (datos.get('entrega_cuando') or ('programada' if fecha else 'ahora')).strip()
    if cuando == 'ahora':
        datos['fecha_hora_entrega'] = ''
        extra['entrega_lo_antes_posible'] = True
    elif cuando != 'programada':
        errores['entrega_cuando'] = [MENSAJE_ELEGIR_CUANDO]

    if datos.get('tipo_entrega') != 'domicilio':
        return DatosDeCuenta(datos, extra, errores, None)

    direccion_id = (datos.get('direccion_id') or '').strip()
    if direccion_id and direccion_id != 'nueva':
        direccion = direccion_de_la_cuenta(cuenta, int(direccion_id)) if _es_id(direccion_id) else None
        if direccion is None:
            errores['direccion_id'] = [MENSAJE_DIRECCION_AJENA]
        elif direccion.zona_id is None or not ZonaEnvio.activas_de(empresa).filter(pk=direccion.zona_id).exists():
            errores['direccion_id'] = [MENSAJE_ZONA_DE_LA_DIRECCION]
        else:
            datos['zona'] = str(direccion.zona_id)
            datos['direccion_entrega'] = texto_de_entrega(
                direccion.direccion, direccion.referencia, direccion.latitud, direccion.longitud)
        return DatosDeCuenta(datos, extra, errores, None)

    guardar = datos.get('guardar_direccion') in VALORES_SI
    zona = (datos.get('zona') or '').strip()
    formulario = DireccionEntregaForm({
        'alias': (datos.get('alias') or '').strip() or ('' if guardar else 'Entrega'),
        'direccion': datos.get('direccion_entrega', ''),
        'zona': zona if _es_id(zona) else '',
        'referencia': datos.get('referencia', ''),
        'latitud': datos.get('latitud', ''),
        'longitud': datos.get('longitud', ''),
        'predeterminada': datos.get('predeterminada'),
    }, empresa=empresa)
    if not formulario.is_valid():
        for campo, lista in formulario.errors.items():
            errores[{'direccion': 'direccion_entrega'}.get(campo, campo)] = list(lista)
        return DatosDeCuenta(datos, extra, errores, None)
    limpio = formulario.cleaned_data
    datos['zona'] = str(limpio['zona'].pk) if limpio['zona'] else ''
    datos['direccion_entrega'] = texto_de_entrega(
        limpio['direccion'], limpio['referencia'], limpio['latitud'], limpio['longitud'])
    if guardar:
        if cuenta.direcciones.count() >= DireccionEntrega.MAXIMO_POR_CUENTA:
            errores['guardar_direccion'] = [MENSAJE_MAXIMO]
        else:
            nueva = limpio
    return DatosDeCuenta(datos, extra, errores, nueva)


@transaction.atomic
def crear_pedido_tienda(empresa, datos, cantidades, clave_envio=None, cupon_id=None):
    """Crea el pedido de la tienda pública y devuelve la `Venta` (estado `pendiente_pago`, canal `tienda`).

    `datos` son los `cleaned_data` de `PedidoPublicoForm`; `cantidades` sale de `leer_cantidades`.
    Todo ocurre en una transacción: si algo falla (`PedidoRechazado`) no queda venta, detalle ni cliente.
    No descuenta stock: eso lo hace la confirmación del dueño (T5).
    `clave_envio` (UUID o None) es la clave que generó el navegador para este intento: se guarda en
    `Venta.token_envio` (único por empresa) para que un envío repetido no cree otro pedido.
    `cupon_id` (R2b, S9) es el cupón de premio que la cuenta del pedido quiere aplicar: se valida y se canjea aquí, en
    la misma transacción del pedido (el que llama la abre). Un descuento baja el subtotal; un cupón de productos suma
    esos productos sin costo. Si el cupón no sirve, `PedidoRechazado({'cupon': [...]})` y no queda nada.
    """
    cupon, regalo = None, {}
    if cupon_id:
        try:
            cupon = cupones_servicio.cupon_para_pedido(empresa, datos.get('cuenta_cliente'), cupon_id)
            regalo = cupones_servicio.productos_del_cupon(cupon)
        except cupones_servicio.CuponError as error:
            raise PedidoRechazado({'cupon': [str(error)]})
    pedidos = Counter(cantidades)
    pedidos.update(regalo)  # el stock se revisa con lo que paga y lo que regala el cupón, juntos
    productos = _productos_del_pedido(empresa, dict(pedidos))
    config = ConfiguracionFactura.obtener_configuracion(empresa.id)
    cedula = datos.get('cedula', '')
    cliente = _cliente_del_pedido(empresa, config, cedula, datos['nombre'], datos['telefono'])

    venta = Venta(
        empresa=empresa,
        cliente=cliente,
        canal='tienda',
        estado='pendiente_pago',
        metodo_pago=datos['metodo_pago'],
        tipo_entrega=datos['tipo_entrega'],
        direccion_entrega=datos.get('direccion_entrega', ''),
        fecha_hora_entrega=datos.get('fecha_hora_entrega'),
        entrega_lo_antes_posible=datos.get('entrega_lo_antes_posible', False),
        nombre_cliente=datos['nombre'],
        telefono_contacto=datos['telefono'],
        ruc_cliente=cedula or (config.id_consumidor_final or CONSUMIDOR_FINAL_SRI),
        # Tienda T4a: el envío sale de la zona que validó la vista (nunca del navegador).
        envio=datos.get('envio') or Decimal('0'),
        zona_envio=datos.get('zona_envio'),
        cuenta_cliente=datos.get('cuenta_cliente'),
        token_envio=clave_envio,
    )
    if cupon is not None:
        subtotal = sum((productos[i].precio * n for i, n in cantidades.items()), Decimal('0'))
        venta.descuento = cupones_servicio.descuento_para(cupon, subtotal)
        venta.notas = f'Cupón aplicado: {cupon.descripcion}' + (
            f' (descuento ${venta.descuento:.2f})' if venta.descuento else '')
    try:
        # El número de factura lo genera save(); la unicidad (empresa, número) se revisa al guardar.
        venta.full_clean(exclude=['numero_factura'])
    except ValidationError as error:
        raise PedidoRechazado(_errores_de_validacion(error))
    venta.save()

    DetalleVenta.objects.bulk_create([
        DetalleVenta(venta=venta, producto=productos[producto_id], precio_unitario=productos[producto_id].precio or 0)
        for producto_id in sorted(cantidades) for _ in range(cantidades[producto_id])
    ] + [
        DetalleVenta(venta=venta, producto=productos[producto_id], precio_unitario=0)  # regalo del cupón de productos
        for producto_id in sorted(regalo) for _ in range(regalo[producto_id])
    ])
    try:
        venta.calcular_total()
    except ValidationError as error:
        raise PedidoRechazado(_errores_de_validacion(error))
    try:
        validar_tope_consumidor_final(venta)  # Tienda T5: misma regla que el mostrador
    except ValidationError as error:
        raise PedidoRechazado({'cedula': error.messages})
    # Lote 3c (S4): constancia del pedido, en la misma transacción que lo crea (lo hace el cliente: sin usuario).
    auditar(empresa, None, 'pedido_creado', venta, f'Pedido {venta.numero_factura} recibido en la tienda',
            {'total': str(venta.total), 'unidades': sum(cantidades.values())})
    if cupon is not None:
        try:
            cupones_servicio.canjear_en_pedido(cupon, venta, venta.descuento)
        except cupones_servicio.CuponError as error:
            raise PedidoRechazado({'cupon': [str(error)]})
    return venta


# ── Comprobante de pago (T4: S5, S6, S9) ─────────────────────────────────────────────────────────────
# Mientras un comprobante está en revisión el cliente puede subir otro (por ejemplo si se equivocó de foto):
# el más reciente es el que cuenta. Se limita cuántos en revisión puede juntar un pedido para que un
# solo enlace no llene el almacenamiento (además del límite de 10 subidas por minuto por IP).
MAX_COMPROBANTES_EN_REVISION = 5
MENSAJE_TIENDA_SUSPENDIDA_COMPROBANTE = 'Esta tienda no está recibiendo pagos por ahora. Contáctala antes de pagar.'
MENSAJE_PAGO_EN_EFECTIVO = 'Este pedido se paga en efectivo al retirar: no necesita comprobante.'
MENSAJE_PEDIDO_SIN_COMPROBANTE = 'Este pedido ya no acepta comprobantes.'
MENSAJE_DEMASIADOS_COMPROBANTES = (
    f'Ya subiste varios comprobantes en revisión ({MAX_COMPROBANTES_EN_REVISION}). '
    'Espera a que el negocio los revise.'
)


class ComprobanteRechazado(Exception):
    """El comprobante no se pudo registrar. `mensaje` está listo para mostrarse al cliente."""

    def __init__(self, mensaje):
        super().__init__(mensaje)
        self.mensaje = mensaje


def motivo_sin_comprobante(venta):
    """Por qué un pedido no acepta comprobante, o None si lo acepta.

    Solo los pedidos por transferencia en `pendiente_pago` lo aceptan. No mira la suscripción de la
    empresa: eso lo decide la vista (`empresa.acceso_activo`).
    """
    if venta.metodo_pago != 'transferencia':
        return MENSAJE_PAGO_EN_EFECTIVO
    if venta.estado != 'pendiente_pago':
        return MENSAJE_PEDIDO_SIN_COMPROBANTE
    return None


def ultimo_comprobante(venta):
    """El comprobante más reciente de ESTE pedido (o None). Nunca mira pedidos ajenos."""
    return venta.comprobantes.order_by('-creado_en', '-id').first()


def _revisar_pedido(venta):
    """Lanza `ComprobanteRechazado` si el pedido ya no puede recibir otro comprobante (estado, pago o tope)."""
    motivo = motivo_sin_comprobante(venta)
    if motivo:
        raise ComprobanteRechazado(motivo)
    if venta.comprobantes.filter(estado='pendiente').count() >= MAX_COMPROBANTES_EN_REVISION:
        raise ComprobanteRechazado(MENSAJE_DEMASIADOS_COMPROBANTES)


def registrar_comprobante(venta, imagen, monto_declarado):
    """Guarda un comprobante `pendiente` para el pedido; el pedido sigue en `pendiente_pago` (S8).

    `imagen` ya debe estar verificada y limpia (ver `ComprobanteForm`). Orden, para no bloquear el pedido
    mientras el archivo viaja al almacenamiento (Cloudinary):
    1. se revisa el pedido sin bloqueo (rechaza rápido, sin subir nada);
    2. se sube el archivo;
    3. con el pedido bloqueado se vuelve a revisar con los datos actuales y se crea la fila; si esa segunda
       revisión (o la base) falla, se borra el archivo recién subido para no dejar basura.
    """
    _revisar_pedido(venta)
    comprobante = ComprobantePago(venta=venta, monto_declarado=monto_declarado)
    comprobante.imagen.save(imagen.name, imagen, save=False)
    try:
        with transaction.atomic():
            actual = Venta.objects.select_for_update().get(pk=venta.pk)
            _revisar_pedido(actual)
            comprobante.venta = actual
            comprobante.save()
    except BaseException:
        comprobante.imagen.storage.delete(comprobante.imagen.name)
        raise
    return comprobante


# ── Panel del dueño (T5: S7, S9, S14) ────────────────────────────────────────────────────────────────
# Todas las reglas de estado viven en TRANSICIONES_PEDIDO. Cada fila es (acción, estado de origen) y dice
# a qué estado pasa el pedido, con qué método de pago se puede y qué hace con el comprobante más reciente.
#
# El stock NO tiene una marca aparte: se deriva del estado. Un pedido retiene stock (ya se descontó)
# mientras está en pagado, en_preparacion, listo, en_camino o completada. Pasar de un estado sin stock a uno con stock
# descuenta; pasar de uno con stock a uno sin stock (solo cancelar) devuelve. `anulada` es terminal, así que
# un pedido anulado no puede devolver el stock dos veces. Si alguien cambiara el estado a mano (admin), esta
# derivación deja de ser fiable: el panel es el único camino previsto para mover un pedido.
ESTADOS_CON_STOCK_RETENIDO = ('pagado', 'en_preparacion', 'listo', 'en_camino', 'completada')

Transicion = namedtuple(
    'Transicion', 'hasta metodo_pago comprobante_a mensaje tipo_entrega', defaults=(None,),
)
# comprobante_a: estado al que pasa el comprobante más reciente (que debe estar `pendiente`), o None si
# la acción no usa comprobante. metodo_pago y tipo_entrega: lo que exige la acción, o None si sirve cualquiera
# (el efectivo solo se acepta con retiro: S14).
TRANSICIONES_PEDIDO = {
    ('confirmar_pago', 'pendiente_pago'): Transicion('pagado', 'transferencia', 'aprobado', 'Pago confirmado.'),
    ('rechazar_pago', 'pendiente_pago'): Transicion(
        'pendiente_pago', 'transferencia', 'rechazado', 'Pago rechazado: el cliente puede subir otro comprobante.'),
    ('aceptar_efectivo', 'pendiente_pago'): Transicion(
        'en_preparacion', 'efectivo', None, 'Pedido aceptado: pasa a preparación.', tipo_entrega='retiro'),
    ('avanzar', 'pagado'): Transicion('en_preparacion', None, None, 'El pedido está en preparación.'),
    ('avanzar', 'en_preparacion'): Transicion('listo', None, None, 'El pedido está listo.'),
    ('avanzar', 'listo'): Transicion('completada', None, None, 'El pedido fue entregado.'),
    # Tienda T4b (S5): a domicilio, «listo» puede pasar a «en camino» y de ahí a entregado.
    ('despachar', 'listo'): Transicion('en_camino', None, None, 'El pedido va en camino.', tipo_entrega='domicilio'),
    ('avanzar', 'en_camino'): Transicion('completada', None, None, 'El pedido fue entregado.'),
    ('cancelar', 'en_camino'): Transicion('anulada', None, None, 'Pedido cancelado.'),
    ('cancelar', 'pendiente_pago'): Transicion('anulada', None, None, 'Pedido cancelado.'),
    ('cancelar', 'pagado'): Transicion('anulada', None, None, 'Pedido cancelado.'),
    ('cancelar', 'en_preparacion'): Transicion('anulada', None, None, 'Pedido cancelado.'),
    ('cancelar', 'listo'): Transicion('anulada', None, None, 'Pedido cancelado.'),
}
ACCIONES_PEDIDO = tuple(dict.fromkeys(accion for accion, _ in TRANSICIONES_PEDIDO))

# Tienda T4b (S5): lo que ve el cliente; los códigos internos no cambian (los reportes siguen igual).
ESTADO_PARA_CLIENTE = {
    'pendiente_pago': 'Recibido', 'pagado': 'Confirmado', 'en_preparacion': 'Preparando',
    'en_camino': 'En camino', 'completada': 'Entregado', 'anulada': 'Cancelado',
}


def estado_para_cliente(venta):
    if venta.estado == 'listo':
        return 'Listo para enviar' if venta.tipo_entrega == 'domicilio' else 'Listo para retirar'
    return ESTADO_PARA_CLIENTE.get(venta.estado, venta.get_estado_display())

# Compra robusta T1c (S3): el cliente solo cancela mientras el negocio no confirmó nada. En `pendiente_pago` ni el pago
# se aprobó (eso lo pasa a `pagado`) ni el efectivo se aceptó (eso lo pasa a `en_preparacion`): ver TRANSICIONES_PEDIDO.
ESTADOS_CANCELABLES_POR_CLIENTE = ('pendiente_pago',)
MAX_MOTIVO_CANCELACION = 300
MENSAJE_CLIENTE_NO_CANCELA = 'Este pedido ya no se puede cancelar desde aquí. Contacta al negocio.'
MENSAJE_MOTIVO_LARGO = f'El motivo es demasiado largo (máximo {MAX_MOTIVO_CANCELACION} caracteres).'


def cliente_puede_cancelar(venta):
    """True si el cliente puede cancelar este pedido ahora (la misma tabla de transiciones decide si es válido)."""
    return (
        venta.estado in ESTADOS_CANCELABLES_POR_CLIENTE
        and TRANSICIONES_PEDIDO.get(('cancelar', venta.estado)) is not None
    )


MENSAJE_ACCION_NO_VALIDA = 'Esa acción no se puede hacer con el pedido en su estado actual. No se cambió nada.'
MENSAJE_SIN_COMPROBANTE_EN_REVISION = 'El pedido no tiene un comprobante en revisión. No se cambió nada.'
MENSAJE_METODO_NO_VALIDO = 'Esa acción no corresponde al método de pago de este pedido. No se cambió nada.'
MENSAJE_EFECTIVO_SOLO_RETIRO = 'Los pedidos en efectivo solo se aceptan para retiro en el local. No se cambió nada.'
# D1: el formulario del panel manda el estado que el dueño tenía en pantalla; si ya no coincide, no se hace nada.
MENSAJE_PEDIDO_CAMBIO = 'El pedido ya cambió de estado; revisa el panel.'
# D2: confirmar y rechazar actúan sobre el comprobante que el dueño estaba viendo, no sobre uno que llegó después.
MENSAJE_COMPROBANTE_CAMBIO = 'El comprobante cambió: el cliente subió otro. Revisa el panel e inténtalo de nuevo.'
MENSAJE_PRODUCTOS_CAMBIARON = 'Los productos del pedido cambiaron mientras se procesaba. Revisa el panel; no se cambió nada.'


class AccionRechazada(Exception):
    """La acción no se aplicó y nada cambió. `mensaje` está listo para mostrarse al dueño."""

    def __init__(self, mensaje):
        super().__init__(mensaje)
        self.mensaje = mensaje


def _problema_de_transicion(venta, transicion, comprobante):
    """Mensaje si `transicion` no se puede aplicar a `venta` ahora; None si se puede."""
    if transicion is None:
        return MENSAJE_ACCION_NO_VALIDA
    if transicion.metodo_pago and venta.metodo_pago != transicion.metodo_pago:
        return MENSAJE_METODO_NO_VALIDO
    if transicion.tipo_entrega and venta.tipo_entrega != transicion.tipo_entrega:
        return MENSAJE_EFECTIVO_SOLO_RETIRO
    if transicion.comprobante_a and (comprobante is None or comprobante.estado != 'pendiente'):
        return MENSAJE_SIN_COMPROBANTE_EN_REVISION
    return None


def acciones_disponibles(venta, comprobante):
    """Acciones que el panel ofrece para este pedido, salidas de la misma tabla que las valida."""
    return [
        accion for accion in ACCIONES_PEDIDO
        if _problema_de_transicion(venta, TRANSICIONES_PEDIDO.get((accion, venta.estado)), comprobante) is None
    ]


def _unidades_del_pedido(venta):
    """{producto_id: unidades} según las filas de detalle (una por unidad). No bloquea nada."""
    return Counter(venta.detalles.values_list('producto_id', flat=True))


def _bloquear_productos(venta, unidades):
    """{producto_id: producto} de la empresa de la venta, bloqueados en orden de pk."""
    return {
        p.pk: p
        for p in Producto.objects.select_for_update().filter(pk__in=unidades, empresa=venta.empresa).order_by('pk')
    }


def _descontar_stock(venta, productos, unidades):
    """Descuenta una unidad por fila de detalle. Si algo no alcanza no toca nada (`AccionRechazada`).

    Misma regla de estado que el mostrador: sin stock el producto queda `vendido` (a nombre del cliente);
    si queda stock conserva su estado, salvo un `vendido` con stock (dato viejo), que pasa a `disponible`.
    """
    for producto_id, cantidad in sorted(unidades.items()):
        producto = productos.get(producto_id)
        if producto is None:
            raise AccionRechazada('Uno de los productos del pedido ya no existe. No se cambió nada.')
        if cantidad > producto.stock:
            quedan = f'solo quedan {producto.stock}' if producto.stock else 'está agotado'
            raise AccionRechazada(
                f'No hay stock suficiente de "{producto.nombre}": el pedido pide {cantidad} y {quedan}. '
                'No se cambió nada.'
            )
    for producto_id, cantidad in unidades.items():
        producto = productos[producto_id]
        producto.stock -= cantidad
        if producto.stock <= 0:
            producto.estado = 'vendido'
            producto.vendido_a = venta.nombre_cliente
        elif producto.estado == 'vendido':
            # Dato viejo incoherente (vendido con stock): al quedar stock, la regla de Producto lo pide disponible.
            producto.estado = 'disponible'
            producto.vendido_a = ''
        producto.save(update_fields=['estado', 'stock', 'vendido_a', 'actualizado_en'])


def _devolver_stock(productos, unidades):
    """Devuelve las unidades descontadas. Un producto `vendido` vuelve a `disponible` (regla de Producto)."""
    for producto_id, cantidad in unidades.items():
        producto = productos.get(producto_id)
        if producto is None:
            continue  # el producto se borró: no hay stock que devolver
        producto.stock += cantidad
        if producto.estado == 'vendido' and producto.stock > 0:
            producto.estado = 'disponible'
            producto.vendido_a = ''
        producto.save(update_fields=['estado', 'stock', 'vendido_a', 'actualizado_en'])


def aplicar_accion_pedido(empresa, venta_id, accion, usuario, estado_actual=None, comprobante_id=None,
                          actor='negocio', motivo=''):
    """Aplica una acción del dueño a un pedido de SU empresa y devuelve el mensaje de éxito.

    `estado_actual` y `comprobante_id` son lo que el dueño tenía en pantalla (campos ocultos del formulario).
    Si el pedido ya cambió de estado, o llegó otro comprobante, no se hace nada: así un doble toque no avanza
    dos pasos y nunca se aprueba un comprobante que el dueño no vio.

    - Otra empresa, venta de mostrador o id inexistente: `Http404` (nada se revela ni cambia).
    - Acción no válida para el estado, método de pago, entrega, comprobante o stock: `AccionRechazada`, sin cambios.
    - `actor='cliente'` (T1c) es el cliente desde su página del pedido: solo puede `cancelar` y solo antes de la
      confirmación (`ESTADOS_CANCELABLES_POR_CLIENTE`); el motivo opcional queda en la auditoría y en las notas.

    Orden de bloqueos (el mismo que la venta de mostrador, productos y luego venta, para no cruzarse con ella):
    1. se leen sin bloquear la venta y sus unidades por producto, y se decide si la acción mueve stock;
    2. si lo mueve, se bloquean los productos por pk;
    3. se bloquea la venta, se vuelve a leer y se rechaza si cambió el estado o los productos.
    SQLite no emite FOR UPDATE: la concurrencia real solo se puede probar en PostgreSQL.
    """
    if accion not in ACCIONES_PEDIDO:
        raise Http404('Acción desconocida.')
    with transaction.atomic():
        previa = Venta.objects.filter(pk=venta_id, empresa=empresa, canal__in=CANALES_PEDIDO).first()
        if previa is None:
            raise Http404('Pedido no encontrado.')
        transicion = TRANSICIONES_PEDIDO.get((accion, previa.estado))
        unidades = _unidades_del_pedido(previa)
        mueve_stock = transicion is not None and (
            (previa.estado in ESTADOS_CON_STOCK_RETENIDO) != (transicion.hasta in ESTADOS_CON_STOCK_RETENIDO)
        )
        productos = _bloquear_productos(previa, unidades) if mueve_stock else {}

        venta = (
            Venta.objects.select_for_update()
            .filter(pk=venta_id, empresa=empresa, canal__in=CANALES_PEDIDO)
            .first()
        )
        if venta is None:
            raise Http404('Pedido no encontrado.')
        if estado_actual != venta.estado or venta.estado != previa.estado:
            raise AccionRechazada(MENSAJE_PEDIDO_CAMBIO)
        if _unidades_del_pedido(venta) != unidades:
            raise AccionRechazada(MENSAJE_PRODUCTOS_CAMBIARON)

        if actor == 'cliente' and (accion != 'cancelar' or not cliente_puede_cancelar(venta)):
            raise AccionRechazada(MENSAJE_CLIENTE_NO_CANCELA)

        comprobante = ultimo_comprobante(venta)
        problema = _problema_de_transicion(venta, transicion, comprobante)
        if problema:
            raise AccionRechazada(problema)
        if transicion.comprobante_a and str(comprobante.pk) != str(comprobante_id or '').strip():
            raise AccionRechazada(MENSAJE_COMPROBANTE_CAMBIO)

        estado_previo = venta.estado
        retenia = venta.estado in ESTADOS_CON_STOCK_RETENIDO
        retiene = transicion.hasta in ESTADOS_CON_STOCK_RETENIDO
        if retiene and not retenia:
            # Tienda T5 (S7): la confirmación factura; el correo sale después del commit y su fallo no la deshace.
            from .factura_correo import enviar_factura_por_id
            transaction.on_commit(lambda venta_id=venta.pk: enviar_factura_por_id(venta_id))
            _descontar_stock(venta, productos, unidades)
            referidos_servicio.al_confirmar_venta(venta)  # Referidos R1b (S6): primera compra confirmada
        elif retenia and not retiene:
            _devolver_stock(productos, unidades)

        if transicion.comprobante_a:
            revisado_en = timezone.now()
            # Los demás comprobantes en revisión del mismo pedido quedan resueltos: ninguno queda pendiente para siempre.
            venta.comprobantes.filter(estado='pendiente').exclude(pk=comprobante.pk).update(
                estado='rechazado', revisado_por=usuario, revisado_en=revisado_en)
            comprobante.estado = transicion.comprobante_a
            comprobante.revisado_por = usuario
            comprobante.revisado_en = revisado_en
            comprobante.save(update_fields=['estado', 'revisado_por', 'revisado_en'])
        if transicion.hasta != venta.estado:
            venta.estado = transicion.hasta
            campos = ['estado', 'actualizado_en']
            if actor == 'cliente' and motivo:
                venta.notas = '\n'.join(filter(None, [venta.notas, f'Cancelado por el cliente. Motivo: {motivo}']))
                campos.append('notas')
            venta.save(update_fields=campos)
            if transicion.hasta == 'pagado':
                programar_aviso_pedido_pagado(venta)  # 4.3.0: después del commit, sin poder revertirlo
            if transicion.hasta == 'anulada':
                referidos_servicio.al_anular_venta(venta)  # Referidos R1b (S6): cancelado, deja de contar
                cupones_servicio.devolver_por_pedido(venta)  # Referidos R2d: el cupón usado vuelve al cliente
        # Lote 3c (S4): cada acción del panel deja constancia, en la misma transacción.
        datos_auditoria = {'de': estado_previo, 'a': venta.estado, 'stock': 'descontado' if retiene and not retenia else
                           'devuelto' if retenia and not retiene else 'sin cambios'}
        if actor == 'cliente':
            datos_auditoria.update(actor='cliente', motivo=motivo)
        auditar(empresa, usuario, f'pedido_{accion}', venta, f'Pedido {venta.numero_factura}: {transicion.mensaje}',
                datos_auditoria)
    return transicion.mensaje


# ── Reclamos (T1d: S3) ───────────────────────────────────────────────────────────────────────────────
ESTADOS_CON_RECLAMO = ('completada', 'anulada')
MENSAJE_RECLAMO_RECIBIDO = 'Recibimos tu reclamo. El negocio lo revisará.'
MENSAJE_RECLAMO_AUN_NO = 'Puedes enviar un reclamo cuando tu pedido ya fue entregado o cancelado.'
MENSAJE_RECLAMO_ABIERTO = 'Ya enviaste un reclamo y el negocio lo está revisando.'
MENSAJE_RECLAMO_VACIO = 'Escribe qué pasó con tu pedido.'
MENSAJE_RECLAMO_LARGO = f'El reclamo es demasiado largo (máximo {MAX_TEXTO_RECLAMO} caracteres).'


class ReclamoRechazado(Exception):
    """El reclamo no se registró. `mensaje` está listo para mostrarse a quien lo envió."""

    def __init__(self, mensaje):
        super().__init__(mensaje)
        self.mensaje = mensaje


def cliente_puede_reclamar(venta):
    """True si el pedido ya terminó (entregado o cancelado) y el cliente aún puede enviar un reclamo."""
    return venta.estado in ESTADOS_CON_RECLAMO


def crear_reclamo(venta, texto):
    """Registra el reclamo del cliente sobre `venta` (un solo reclamo abierto por pedido) y lo audita.

    Con el pedido bloqueado se vuelve a revisar el estado y que no haya otro reclamo abierto; la restricción
    única de la base cubre el caso de dos envíos a la vez en bases que no emiten FOR UPDATE.
    """
    texto = (texto or '').strip()
    if not texto:
        raise ReclamoRechazado(MENSAJE_RECLAMO_VACIO)
    if len(texto) > MAX_TEXTO_RECLAMO:
        raise ReclamoRechazado(MENSAJE_RECLAMO_LARGO)
    try:
        with transaction.atomic():
            actual = Venta.objects.select_for_update().get(pk=venta.pk)
            if not cliente_puede_reclamar(actual):
                raise ReclamoRechazado(MENSAJE_RECLAMO_AUN_NO)
            if actual.reclamos.filter(atendido=False).exists():
                raise ReclamoRechazado(MENSAJE_RECLAMO_ABIERTO)
            reclamo = ReclamoPedido.objects.create(venta=actual, texto=texto)
            auditar(actual.empresa, None, 'pedido_reclamo', actual,
                    f'Pedido {actual.numero_factura}: el cliente envió un reclamo',
                    {'actor': 'cliente', 'reclamo': reclamo.pk, 'estado': actual.estado})
    except IntegrityError:
        raise ReclamoRechazado(MENSAJE_RECLAMO_ABIERTO)
    return reclamo


def alternar_reclamo(empresa, reclamo_id, usuario):
    """El dueño marca un reclamo de SU empresa como atendido o lo reabre; devuelve el mensaje de éxito.

    Otra empresa o id inexistente: `Http404`. Reabrir con otro reclamo ya abierto en el pedido: `ReclamoRechazado`.
    """
    try:
        with transaction.atomic():
            reclamo = ReclamoPedido.objects.select_for_update().select_related('venta').filter(
                pk=reclamo_id, venta__empresa=empresa).first()
            if reclamo is None:
                raise Http404('Reclamo no encontrado.')
            venta = reclamo.venta
            if reclamo.atendido:
                if venta.reclamos.filter(atendido=False).exists():
                    raise ReclamoRechazado('El pedido ya tiene otro reclamo abierto. Atiéndelo primero.')
                reclamo.atendido, reclamo.atendido_por, reclamo.atendido_en = False, None, None
                accion, mensaje = 'reclamo_reabierto', 'Reclamo reabierto.'
            else:
                reclamo.atendido, reclamo.atendido_por, reclamo.atendido_en = True, usuario, timezone.now()
                accion, mensaje = 'reclamo_atendido', 'Reclamo marcado como atendido.'
            reclamo.save(update_fields=['atendido', 'atendido_por', 'atendido_en'])
            auditar(empresa, usuario, accion, venta, f'Pedido {venta.numero_factura}: {mensaje}',
                    {'reclamo': reclamo.pk})
    except IntegrityError:
        raise ReclamoRechazado('El pedido ya tiene otro reclamo abierto. Atiéndelo primero.')
    return mensaje
