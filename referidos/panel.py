"""Estadísticas y costos del programa de referidos de UNA empresa (R3, S4, S11).

Todo se filtra por empresa. El costo es una ESTIMACIÓN a partir de la copia de reglas que cada premio guardó al
emitirse (`Cupon.reglas`): descuento fijo, o productos a su precio de venta. Los descuentos en porcentaje se cuentan
aparte porque su costo depende de cuánto compre el cliente. El ranking solo muestra el nombre de quienes tienen el
consentimiento vigente de «Sorteos y ranking»; los demás salen como «Cliente sin consentimiento», sin ningún dato.
"""
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from clientes.models import CuentaCliente, ConsentimientoCliente
from cupones.models import Cupon
from productos.models import Producto

from .models import Referido

TOP_REFERIDORES = 10
SIN_CONSENTIMIENTO = 'Cliente sin consentimiento'
CENTAVOS = Decimal('0.01')


def _decimal(valor):
    try:
        return Decimal(str(valor))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0')


def _inicio_de_mes():
    return timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _precios_actuales(empresa, canjeados):
    """Precio de hoy de los productos de ESTA empresa citados en las copias que no guardaron su precio."""
    ids = {fila.get('producto_id') for cupon in canjeados
           for fila in cupon.reglas.get('nivel', {}).get('productos', []) if fila.get('precio') is None}
    ids = {i for i in ids if isinstance(i, int) and 0 < i < 10 ** 9}
    return dict(Producto.objects.filter(empresa=empresa, pk__in=ids).values_list('pk', 'precio'))


def costo_de_canjeados(empresa, canjeados):
    """`(costo, canjeados en porcentaje)` de los premios canjeados, según la copia de reglas de cada uno."""
    canjeados = list(canjeados)
    precios = _precios_actuales(empresa, canjeados)
    total, porcentajes = Decimal('0'), 0
    for cupon in canjeados:
        nivel = cupon.reglas.get('nivel') or {}
        tipo = nivel.get('tipo_premio') or cupon.tipo
        if tipo == 'descuento_fijo':
            total += _decimal(nivel.get('valor', cupon.valor))
        elif tipo == 'descuento_pct':
            porcentajes += 1
        elif tipo == 'productos':
            for fila in nivel.get('productos', []):
                precio = fila.get('precio')
                precio = _decimal(precio) if precio is not None else precios.get(fila.get('producto_id'), Decimal('0'))
                total += precio * _entero(fila.get('cantidad'))
    return total.quantize(CENTAVOS), porcentajes


def _entero(valor):
    try:
        return max(int(valor), 0)
    except (TypeError, ValueError):
        return 0


def _top(empresa):
    consentido = Exists(ConsentimientoCliente.objects.filter(
        cuenta=OuterRef('referidor'), empresa=empresa, finalidad=ConsentimientoCliente.SORTEOS,
        revocado_en__isnull=True))
    filas = list(Referido.objects.filter(empresa=empresa, estado='valido').values('referidor')
                 .annotate(validos=Count('pk'), consentido=consentido).order_by('-validos', 'referidor')
                 [:TOP_REFERIDORES])
    # Los nombres se leen SOLO de quienes tienen consentimiento vigente: los demás nunca se cargan.
    nombres = dict(CuentaCliente.objects.filter(
        empresa=empresa, pk__in=[f['referidor'] for f in filas if f['consentido']]).values_list('pk', 'nombre'))
    premios = dict(Cupon.objects.filter(empresa=empresa, origen='referido', cuenta__in=[f['referidor'] for f in filas])
                   .values('cuenta').annotate(n=Count('pk')).values_list('cuenta', 'n'))
    return [{'nombre': nombres.get(f['referidor'], SIN_CONSENTIMIENTO) if f['consentido'] else SIN_CONSENTIMIENTO,
             'validos': f['validos'], 'premios': premios.get(f['referidor'], 0)} for f in filas]


def estadisticas(empresa):
    ahora = timezone.now()
    referidos = Referido.objects.filter(empresa=empresa)
    premios = Cupon.objects.filter(empresa=empresa, origen='referido')
    costo, porcentajes = costo_de_canjeados(empresa, premios.filter(estado='canjeado'))
    vencido = Q(estado='vencido') | Q(estado='disponible', vence_en__lte=ahora)
    return {
        'referidos_mes': referidos.filter(creado_en__gte=_inicio_de_mes()).count(),
        'en_revision': referidos.filter(estado='en_revision').count(),
        'premios_emitidos': premios.count(),
        'premios_canjeados': premios.filter(estado='canjeado').count(),
        'premios_vencidos': premios.filter(vencido).count(),
        'premios_disponibles': premios.filter(estado='disponible', vence_en__gt=ahora).count(),
        'costo_estimado': costo, 'canjeados_porcentaje': porcentajes,
        'top': _top(empresa),
    }
