"""Servicio de cupones (referidos R0b, S9, S12). Toda emisión y todo canje pasan por aquí.

- `emitir` es idempotente por `origen_id`: llamarlo dos veces con el mismo id deja un solo cupón.
- `canjear_en_caja` es atómico: bloquea el cupón y sus productos (en orden de pk), valida todo y recién
  entonces descuenta el stock. Dos cajas a la vez nunca descuentan dos veces: la segunda ve «ya canjeado».
- `cupon_para_pedido` + `canjear_en_pedido` (R2b) canjean en línea, en la MISMA transacción del pedido de la tienda.
- `devolver_por_pedido` (R2d) devuelve al cliente el cupón usado en un pedido que se cancela; es idempotente.
- Todo se busca SIEMPRE dentro de la empresa; un cupón de otra tienda responde igual que uno inexistente.
- Nunca se escribe el token ni el código en la auditoría ni en los registros.
"""
import hashlib
import re
import secrets
from collections import namedtuple
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core import signing
from django.db import IntegrityError, transaction
from django.utils import timezone

from clientes.cuentas import ALFABETO_CODIGO, LARGO_CODIGO, normalizar_codigo
from productos.models import Producto
from ventas.auditoria import auditar

from .models import SAL_QR, Cupon, CuponProducto

MSG_NO_ENCONTRADO = 'No encontramos ese cupón en esta tienda.'
MSG_QR_INVALIDO = 'Este QR no es válido. Prueba con el código corto de respaldo.'
MSG_CANJEADO = 'Este cupón ya fue canjeado.'
MSG_VENCIDO = 'Este cupón está vencido.'
MSG_ANULADO = 'Este cupón fue anulado.'
MSG_INGRESAR = 'Ingresa a tu cuenta para usar un cupón.'
MAX_DIGITOS_ID = 9
MAX_TEXTO = 600  # un QR firmado mide ~80 caracteres: más que esto es basura
_TEXTO_CODIGO = re.compile(r'[A-Za-z0-9 \-]+')

Canje = namedtuple('Canje', 'cupon resumen')


class CuponError(Exception):
    """Error de negocio con un mensaje en español listo para mostrarse al usuario."""


def _hash(texto):
    return hashlib.sha256(texto.encode('utf-8')).hexdigest()


def _validar(empresa, cuenta, tipo, valor, productos, dias):
    if cuenta.empresa_id != empresa.pk:
        raise CuponError('La cuenta del cliente no pertenece a esta tienda.')
    if tipo not in dict(Cupon.TIPOS):
        raise CuponError('Elige un tipo de cupón válido.')
    if not 1 <= dias <= 3650:
        raise CuponError('La vigencia debe estar entre 1 y 3650 días.')
    if tipo == 'productos':
        if not productos:
            raise CuponError('Elige al menos un producto para el cupón.')
        for producto, cantidad in productos:
            if producto.empresa_id != empresa.pk:
                raise CuponError('Uno de los productos no pertenece a esta tienda.')
            if cantidad < 1:
                raise CuponError('La cantidad de cada producto debe ser al menos 1.')
        return Decimal(0)
    valor = Decimal(valor)
    if valor.is_finite() and abs(valor) < Decimal('1000000000'):  # fuera de rango, quantize lanzaría (500)
        valor = valor.quantize(Decimal('0.01'))  # se valida lo que se va a guardar (0.004 → 0, 99999999.999 → 1e8)
    if not valor.is_finite() or valor <= 0:
        raise CuponError('El valor del descuento debe ser mayor que cero.')
    if tipo == 'descuento_pct' and valor > 100:
        raise CuponError('El descuento en porcentaje no puede pasar de 100.')
    if valor >= Decimal('100000000'):
        raise CuponError('El valor del descuento es demasiado alto.')
    return valor.quantize(Decimal('0.01'))


def emitir(empresa, cuenta, *, origen, descripcion, tipo, valor=0, productos=(), dias=30, reglas=None,
           origen_id='', creado_por=None):
    """Crea un cupón y devuelve `(cupon, creado)`. `productos` es una lista de `(Producto, cantidad)`.

    Con `origen_id` repetido no crea otro: devuelve el que ya existe y `creado=False`.
    """
    productos = list(productos)
    valor = _validar(empresa, cuenta, tipo, valor, productos, dias)
    descripcion = (descripcion or '').strip()
    if not descripcion:
        raise CuponError('Escribe una descripción para el cupón.')
    if origen_id:
        existente = Cupon.objects.filter(empresa=empresa, origen_id=origen_id).first()
        if existente:
            return existente, False
    for _ in range(5):
        token = secrets.token_urlsafe(24)
        codigo = ''.join(secrets.choice(ALFABETO_CODIGO) for _ in range(LARGO_CODIGO))
        try:
            with transaction.atomic():
                cupon = Cupon.objects.create(
                    empresa=empresa, cuenta=cuenta, origen=origen, descripcion=descripcion[:200], tipo=tipo,
                    valor=valor, reglas=reglas or {}, vence_en=timezone.now() + timedelta(days=dias),
                    creado_por=creado_por if getattr(creado_por, 'is_authenticated', False) else None,
                    origen_id=origen_id, token=token, codigo_corto=codigo,
                    token_hash=_hash(token), codigo_hash=_hash(codigo))
                CuponProducto.objects.bulk_create([
                    CuponProducto(cupon=cupon, producto=p, nombre=p.nombre[:200], cantidad=c) for p, c in productos])
            return cupon, True
        except IntegrityError:
            # Otra petición emitió el mismo origen_id a la vez, o el código corto chocó: se reintenta.
            existente = origen_id and Cupon.objects.filter(empresa=empresa, origen_id=origen_id).first()
            if existente:
                return existente, False
    raise CuponError('No pudimos generar el cupón. Intenta de nuevo.')


def buscar_para_canje(empresa, texto):
    """El cupón de ESTA empresa que corresponde al QR firmado o al código corto. `CuponError` si no hay."""
    texto = (texto or '').strip()
    if not texto or len(texto) > MAX_TEXTO:
        raise CuponError(MSG_NO_ENCONTRADO)
    if ':' in texto:  # QR firmado
        try:
            token = signing.loads(texto, salt=SAL_QR)['t']
            filtro = {'token_hash': _hash(token)}
        except (signing.BadSignature, ValueError, TypeError, KeyError, UnicodeError):
            raise CuponError(MSG_QR_INVALIDO)
    else:  # código corto de respaldo: sin importar mayúsculas, espacios ni guiones
        codigo = normalizar_codigo(texto) if _TEXTO_CODIGO.fullmatch(texto) else ''
        if len(codigo) != LARGO_CODIGO:
            raise CuponError(MSG_NO_ENCONTRADO)
        filtro = {'codigo_hash': _hash(codigo)}
    cupon = Cupon.objects.filter(empresa=empresa, **filtro).first()
    if cupon is None:
        raise CuponError(MSG_NO_ENCONTRADO)
    return cupon


def resumen_del_premio(cupon):
    if cupon.tipo == 'productos':
        lineas = ', '.join(f'{p.cantidad} × {p.nombre}' for p in cupon.productos.all())
        return f'Entrega al cliente: {lineas}.'
    if cupon.tipo == 'descuento_fijo':
        return f'Aplica un descuento de ${cupon.valor:.2f} a la compra del cliente.'
    return f'Aplica un descuento del {cupon.valor:.2f} % a la compra del cliente.'


def _rechazar_por_producto(empresa, usuario, cupon, motivo, nombre, mensaje, **datos):
    auditar(empresa, usuario, 'cupon_canje_rechazado', cupon, f'Canje rechazado: {mensaje}',
            {'motivo': motivo, 'producto': nombre, **datos})
    return mensaje


def _problema_de_stock(empresa, usuario, cupon):
    """`(mensaje, None)` si algún producto falta o ya no existe (y deja auditoría); `(None, datos)` si alcanza."""
    filas = list(cupon.productos.order_by('pk'))
    ids = {f.producto_id for f in filas if f.producto_id}
    productos = {p.pk: p for p in Producto.objects.select_for_update().filter(
        pk__in=ids, empresa=empresa).order_by('pk')}
    necesita = {}
    for fila in filas:
        if fila.producto_id not in productos:
            mensaje = f'No se pudo canjear: el producto «{fila.nombre}» ya no existe en el catálogo.'
            return _rechazar_por_producto(empresa, usuario, cupon, 'producto_eliminado', fila.nombre, mensaje), None
        necesita[fila.producto_id] = necesita.get(fila.producto_id, 0) + fila.cantidad
    for producto_id, cantidad in sorted(necesita.items()):
        producto = productos[producto_id]
        if cantidad > producto.stock:
            quedan = f'solo hay {producto.stock}' if producto.stock else 'está agotado'
            mensaje = (f'No se pudo canjear: no hay stock suficiente de «{producto.nombre}» '
                       f'(el cupón pide {cantidad} y {quedan}). El cupón sigue disponible.')
            return _rechazar_por_producto(empresa, usuario, cupon, 'sin_stock', producto.nombre, mensaje,
                                          pide=cantidad, hay=producto.stock), None
    return None, (productos, necesita)


def _descontar(productos, necesita, nombre_cliente):
    for producto_id, cantidad in sorted(necesita.items()):
        producto = productos[producto_id]
        producto.stock -= cantidad
        if producto.stock <= 0:  # misma regla que la venta de mostrador
            producto.estado, producto.vendido_a = 'vendido', nombre_cliente[:200]
        elif producto.estado == 'vendido':
            producto.estado, producto.vendido_a = 'disponible', ''
        producto.save(update_fields=['estado', 'stock', 'vendido_a', 'actualizado_en'])


def canjear_en_caja(empresa, texto, usuario):
    """Canjea el cupón en el local. Devuelve `Canje(cupon, resumen)` o lanza `CuponError` sin cambiar el stock."""
    cupon_id = buscar_para_canje(empresa, texto).pk
    error = None
    with transaction.atomic():
        cupon = Cupon.objects.select_for_update().select_related('cuenta').get(pk=cupon_id, empresa=empresa)
        if cupon.estado == 'canjeado':
            error = MSG_CANJEADO
        elif cupon.estado == 'anulado':
            error = MSG_ANULADO
        elif cupon.estado == 'vencido':
            error = MSG_VENCIDO
        elif cupon.vence_en <= timezone.now():
            cupon.estado = 'vencido'
            cupon.save(update_fields=['estado'])
            auditar(empresa, usuario, 'cupon_vencido', cupon, 'Cupón vencido al intentar canjearlo', {'canal': 'caja'})
            error = MSG_VENCIDO
        else:
            error, bloqueados = _problema_de_stock(empresa, usuario, cupon)
            if error is None:
                productos, necesita = bloqueados
                _descontar(productos, necesita, cupon.cuenta.nombre)
                cupon.estado, cupon.canjeado_en, cupon.canal_canje = 'canjeado', timezone.now(), 'caja'
                cupon.canjeado_por = usuario if getattr(usuario, 'is_authenticated', False) else None
                cupon.save(update_fields=['estado', 'canjeado_en', 'canal_canje', 'canjeado_por'])
                auditar(empresa, usuario, 'cupon_canjeado', cupon, f'Cupón canjeado en caja: {cupon.descripcion}',
                        {'canal': 'caja', 'tipo': cupon.tipo, 'valor': str(cupon.valor),
                         'productos': {str(k): v for k, v in necesita.items()}})
    if error:
        raise CuponError(error)
    return Canje(cupon, resumen_del_premio(cupon))


def anular(empresa, cupon_id, motivo, usuario, cuenta=None):
    """Anula un cupón disponible de ESTA empresa (y de `cuenta`, si se indica). `CuponError` si no."""
    with transaction.atomic():
        cupones = Cupon.objects.select_for_update().filter(pk=cupon_id, empresa=empresa)
        if cuenta is not None:
            cupones = cupones.filter(cuenta=cuenta)
        cupon = cupones.first()
        if cupon is None:
            raise CuponError(MSG_NO_ENCONTRADO)
        if cupon.estado != 'disponible':
            raise CuponError({'canjeado': MSG_CANJEADO, 'anulado': MSG_ANULADO}.get(cupon.estado, MSG_VENCIDO))
        cupon.estado, cupon.anulado_motivo = 'anulado', (motivo or '').strip()[:200]
        cupon.save(update_fields=['estado', 'anulado_motivo'])
        auditar(empresa, usuario, 'cupon_anulado', cupon, f'Cupón anulado: {cupon.descripcion}',
                {'motivo': cupon.anulado_motivo})
    return cupon


def marcar_vencidos(empresa, ahora=None):
    """Marca `vencido` los cupones disponibles de ESTA empresa cuya fecha ya pasó. Devuelve cuántos (R3, idempotente).

    Cada cupón se bloquea y se vuelve a revisar: uno canjeado a la vez en caja no se pisa. Audita cada cambio sin
    token ni código.
    """
    ahora = ahora or timezone.now()
    ids = list(Cupon.objects.filter(empresa=empresa, estado='disponible', vence_en__lte=ahora)
               .values_list('pk', flat=True))
    marcados = 0
    for pk in ids:
        with transaction.atomic():
            cupon = Cupon.objects.select_for_update().filter(pk=pk, empresa=empresa, estado='disponible',
                                                             vence_en__lte=ahora).first()
            if cupon is None:
                continue
            cupon.estado = 'vencido'
            cupon.save(update_fields=['estado'])
            auditar(empresa, None, 'cupon_vencido', cupon, f'Cupón vencido: {cupon.descripcion}',
                    {'origen': cupon.origen, 'tipo': cupon.tipo})
            marcados += 1
    return marcados


# ── Canje en línea (R2b, S9): el cupón del cliente aplicado al carrito de la tienda ───────────────────────────────

def disponibles_de(empresa, cuenta):
    """Los cupones que `cuenta` puede aplicar hoy en el carrito de ESTA empresa (disponibles y sin vencer)."""
    if cuenta is None or cuenta.empresa_id != empresa.pk:
        return Cupon.objects.none()
    return (Cupon.objects.filter(empresa=empresa, cuenta=cuenta, estado='disponible', vence_en__gt=timezone.now())
            .order_by('vence_en', 'pk'))


def cupon_para_pedido(empresa, cuenta, cupon_id):
    """Bloquea y valida el cupón que el cliente quiere aplicar a su pedido. Debe llamarse DENTRO de la transacción.

    Solo sirve un cupón disponible, sin vencer, de ESTA empresa y de ESTA cuenta; el de otra persona o tienda responde
    igual que uno inexistente. No cambia nada: el canje se confirma con `canjear_en_pedido`.
    """
    if cuenta is None:
        raise CuponError(MSG_INGRESAR)
    crudo = str(cupon_id or '').strip()
    if not (crudo.isascii() and crudo.isdecimal() and len(crudo) <= MAX_DIGITOS_ID):
        raise CuponError(MSG_NO_ENCONTRADO)
    cupon = Cupon.objects.select_for_update().filter(pk=int(crudo), empresa=empresa, cuenta=cuenta).first()
    if cupon is None or cuenta.empresa_id != empresa.pk:
        raise CuponError(MSG_NO_ENCONTRADO)
    if cupon.estado == 'canjeado':
        raise CuponError(MSG_CANJEADO)
    if cupon.estado == 'anulado':
        raise CuponError(MSG_ANULADO)
    if cupon.estado == 'vencido' or cupon.vence_en <= timezone.now():
        raise CuponError(MSG_VENCIDO)
    return cupon


def productos_del_cupon(cupon):
    """`{producto_id: cantidad}` de un cupón de productos ({} si es de descuento). `CuponError` si uno ya no existe."""
    cantidades = {}
    if cupon.tipo != 'productos':
        return cantidades
    for fila in cupon.productos.order_by('pk'):
        if fila.producto_id is None:
            raise CuponError(f'El producto «{fila.nombre}» de tu cupón ya no existe en el catálogo.')
        cantidades[fila.producto_id] = cantidades.get(fila.producto_id, 0) + fila.cantidad
    return cantidades


def descuento_para(cupon, subtotal):
    """Cuánto descuenta el cupón sobre `subtotal` (solo los productos que paga el cliente); nunca más que el subtotal."""
    subtotal = Decimal(subtotal)
    if cupon.tipo == 'descuento_fijo':
        descuento = Decimal(cupon.valor)
    elif cupon.tipo == 'descuento_pct':
        descuento = subtotal * Decimal(cupon.valor) / Decimal(100)
    else:
        return Decimal('0.00')
    return min(descuento, subtotal).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def canjear_en_pedido(cupon, venta, descuento):
    """Marca el cupón (ya validado y bloqueado por `cupon_para_pedido`) como canjeado en línea en `venta`.

    El UPDATE es condicional (`estado='disponible'`): aunque la base no bloquee filas, un cupón nunca se canjea dos veces.
    """
    canjeados = Cupon.objects.filter(pk=cupon.pk, empresa=venta.empresa, estado='disponible').update(
        estado='canjeado', canjeado_en=timezone.now(), canal_canje='online', venta=venta, canjeado_por=None)
    if not canjeados:
        raise CuponError(MSG_CANJEADO)
    cupon.refresh_from_db()
    auditar(venta.empresa, None, 'cupon_canjeado', cupon, f'Cupón canjeado en línea: {cupon.descripcion}',
            {'canal': 'online', 'tipo': cupon.tipo, 'valor': str(cupon.valor), 'descuento': str(descuento),
             'pedido': venta.numero_factura})
    return cupon


def devolver_por_pedido(venta):
    """Devuelve al cliente el cupón que canjeó en línea en `venta`, que se canceló antes de entregarse (R2d).

    El cupón vuelve a `disponible` con su vencimiento original; si ya venció, pasa a `vencido`. Solo toca cupones de la
    MISMA empresa, canjeados en línea en ESTE pedido: nunca uno de caja, de otro pedido ni de otra tienda, y uno
    anulado por el negocio no resucita. Es idempotente (el UPDATE exige `canjeado`) y audita sin token ni código.
    Se llama dentro de la transacción de la cancelación (y es atómico por sí solo). Devuelve cuántos cupones cambió.
    """
    devueltos = 0
    ahora = timezone.now()
    filtro = dict(empresa=venta.empresa, venta=venta, estado='canjeado', canal_canje='online')
    with transaction.atomic():
        for cupon in Cupon.objects.select_for_update().filter(**filtro).order_by('pk'):
            nuevo = 'disponible' if cupon.vence_en > ahora else 'vencido'
            cambiados = Cupon.objects.filter(pk=cupon.pk, **filtro).update(
                estado=nuevo, canjeado_en=None, canal_canje='', venta=None, canjeado_por=None)
            if not cambiados:
                continue
            cupon.refresh_from_db()
            auditar(venta.empresa, None, 'cupon_devuelto', cupon,
                    f'Cupón devuelto por pedido cancelado: {cupon.descripcion}',
                    {'pedido': venta.numero_factura, 'a': nuevo, 'tipo': cupon.tipo})
            devueltos += 1
    return devueltos
