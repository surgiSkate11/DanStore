"""Mega sistema F4: indicadores de monitoreo por negocio y en total. Solo conteos y tiempos (D4): ningún dato personal.

Una sola función, `indicadores()`, calcula todo con consultas agregadas por negocio (nunca una por negocio):
- visitas: suma de `VisitaDia` (hoy y los `dias - 1` anteriores).
- pedidos, cancelados: `Venta` con canal «tienda» creadas en la ventana; cancelado = estado `anulada`.
- rechazados: comprobantes de pago rechazados (rechazar el pago deja el pedido en `pendiente_pago`, no lo anula).
- tiempo de confirmación: promedio entre la marca `pedido_creado` y la primera confirmación del pedido
  (`pedido_confirmar_pago` o `pedido_aceptar_efectivo`) en `RegistroAuditoria`; no hace falta un campo nuevo en ventas.
- reseñas: solo las visibles (cantidad y promedio, como las ve el comprador; no dependen de la ventana).
- reclamos abiertos: `ReclamoPedido` sin atender (foto de hoy; no depende de la ventana).
"""
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from resenas.models import Resena
from ventas.models import ComprobantePago, RegistroAuditoria, ReclamoPedido, Venta

from .models import VisitaDia

DIAS_POR_DEFECTO = 30
DIAS_MAXIMOS = 365
OPCIONES_DE_VENTANA = (7, 30, 90)
ACCIONES_CONFIRMACION = ('pedido_confirmar_pago', 'pedido_aceptar_efectivo')
SIN_DATOS = 'sin datos'


def dias_de(texto):
    """Días de la ventana desde el texto de `?dias=`: entero de 1 a 365 o, si no sirve, 30."""
    texto = (texto or '').strip()
    if len(texto) <= 3 and texto.isascii() and texto.isdigit() and 1 <= int(texto) <= DIAS_MAXIMOS:
        return int(texto)
    return DIAS_POR_DEFECTO


def formatear_duracion(duracion):
    """«sin datos», «menos de 1 min», «20 min», «1 h 10 min» o «2 h»."""
    if duracion is None:
        return SIN_DATOS
    minutos = max(0, round(duracion.total_seconds() / 60))
    if minutos < 1:
        return 'menos de 1 min'
    horas, resto = divmod(minutos, 60)
    if not horas:
        return f'{resto} min'
    return f'{horas} h {resto} min' if resto else f'{horas} h'


@dataclass
class Indicadores:
    visitas: int = 0
    pedidos: int = 0
    cancelados: int = 0
    rechazados: int = 0
    confirmados: int = 0                    # pedidos con confirmación medida
    tiempo_confirmacion: timedelta | None = None   # promedio; None = sin datos
    resenas: int = 0
    promedio_resenas: float | None = None
    reclamos_abiertos: int = 0

    @property
    def tiempo_confirmacion_texto(self):
        return formatear_duracion(self.tiempo_confirmacion)


@dataclass
class Resultado:
    dias: int
    desde: object                           # primer día de la ventana (date)
    por_empresa: dict = field(default_factory=dict)
    total: Indicadores = field(default_factory=Indicadores)

    def de(self, empresa_id):
        return self.por_empresa.get(empresa_id) or Indicadores()


def _inicio_de_ventana(dias, ahora=None):
    desde = timezone.localdate(ahora) - timedelta(days=dias - 1)
    return desde, timezone.make_aware(datetime.combine(desde, time.min))


def indicadores(dias=DIAS_POR_DEFECTO, empresa_ids=None, ahora=None):
    """Indicadores por negocio (`Resultado.por_empresa`, solo negocios con algo que contar) y en total.

    `empresa_ids` limita todo a esos negocios (la ficha pide solo el suyo); sin él se calcula para todos.
    """
    desde, desde_hora = _inicio_de_ventana(dias, ahora)
    por_empresa = {}

    def de(empresa_id):
        return por_empresa.setdefault(empresa_id, Indicadores())

    def limitar(consulta, campo):
        return consulta if empresa_ids is None else consulta.filter(**{f'{campo}__in': list(empresa_ids)})

    for fila in limitar(VisitaDia.objects.filter(fecha__gte=desde), 'empresa_id').values('empresa_id').annotate(n=Sum('total')):
        de(fila['empresa_id']).visitas = fila['n'] or 0

    pedidos = limitar(Venta.objects.filter(canal='tienda', creado_en__gte=desde_hora), 'empresa_id')
    for fila in pedidos.values('empresa_id').annotate(
            n=Count('id'), cancelados=Count('id', filter=Q(estado='anulada'))):
        indicador = de(fila['empresa_id'])
        indicador.pedidos, indicador.cancelados = fila['n'], fila['cancelados']

    rechazados = limitar(ComprobantePago.objects.filter(estado='rechazado', revisado_en__gte=desde_hora),
                         'venta__empresa_id')
    for fila in rechazados.values('venta__empresa_id').annotate(n=Count('id')):
        de(fila['venta__empresa_id']).rechazados = fila['n']

    creacion = RegistroAuditoria.objects.filter(
        empresa_id=OuterRef('empresa_id'), modelo='venta', accion='pedido_creado',
        objeto_id=OuterRef('objeto_id')).values('creado')[:1]
    confirmaciones = limitar(
        RegistroAuditoria.objects.filter(modelo='venta', accion__in=ACCIONES_CONFIRMACION)
        .annotate(creado_pedido=Subquery(creacion)).filter(creado_pedido__gte=desde_hora), 'empresa_id')
    espera = ExpressionWrapper(F('creado') - F('creado_pedido'), output_field=DurationField())
    for fila in confirmaciones.values('empresa_id').annotate(n=Count('id'), promedio=Avg(espera)):
        indicador = de(fila['empresa_id'])
        indicador.confirmados, indicador.tiempo_confirmacion = fila['n'], fila['promedio']

    resenas = limitar(Resena.objects.filter(visible=True), 'empresa_id')
    for fila in resenas.values('empresa_id').annotate(n=Count('id'), promedio=Avg('estrellas')):
        indicador = de(fila['empresa_id'])
        indicador.resenas = fila['n']
        indicador.promedio_resenas = float(fila['promedio']) if fila['promedio'] is not None else None

    reclamos = limitar(ReclamoPedido.objects.filter(atendido=False), 'venta__empresa_id')
    for fila in reclamos.values('venta__empresa_id').annotate(n=Count('id')):
        de(fila['venta__empresa_id']).reclamos_abiertos = fila['n']

    return Resultado(dias=dias, desde=desde, por_empresa=por_empresa, total=_sumar(por_empresa.values()))


def _sumar(lista):
    """Total de todos los negocios; promedios ponderados por cantidad (no el promedio de los promedios)."""
    total = Indicadores()
    espera = timedelta()
    estrellas = 0.0
    for i in lista:
        total.visitas += i.visitas
        total.pedidos += i.pedidos
        total.cancelados += i.cancelados
        total.rechazados += i.rechazados
        total.reclamos_abiertos += i.reclamos_abiertos
        total.confirmados += i.confirmados
        total.resenas += i.resenas
        if i.tiempo_confirmacion is not None:
            espera += i.tiempo_confirmacion * i.confirmados
        if i.promedio_resenas is not None:
            estrellas += i.promedio_resenas * i.resenas
    if total.confirmados:
        total.tiempo_confirmacion = espera / total.confirmados
    if total.resenas:
        total.promedio_resenas = estrellas / total.resenas
    return total
