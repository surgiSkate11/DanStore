"""Mega sistema F2: reglas del directorio público (plan §2.2). Solo lectura: mirar el directorio no escribe nada.

- `visibles()`: la única consulta de qué negocios aparecen. Es `FichaMega.activo` más el equivalente SQL de
  `empresas.modulos.tienda_abierta` (los negocios que pierden acceso desaparecen solos, sin escribir nada).
- `estado_horario()`: abierto / cerrado / horario no disponible, sin crear filas ni usar el horario por defecto.
- `categorias()` y `buscar()`: lo que muestran el inicio y las páginas de categoría.
- F9: `con_datos()` anota (en la misma consulta de la página, sin consultas por negocio) el estado del horario, el
  resumen de reseñas y los datos de las insignias; `buscar(abierto_ahora=True)` filtra por «abierto ahora» en SQL.
"""
from django.db import models
from django.db.models import Avg, Count, Exists, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from empresas.models import AjustesTienda, Empresa, HorarioAtencion
from empresas.modulos import MODULO_TIENDA
from resenas.models import Resena
from usuarios.models import ModuloSaaS

from . import insignias
from .models import CategoriaMega

POR_PAGINA = 12      # tope de negocios por página (el costo de cada página no crece con el total de negocios)
MAX_BUSQUEDA = 60

ABIERTO = 'abierto'
CERRADO = 'cerrado'
NO_DISPONIBLE = 'no_disponible'


def visibles():
    """Empresas que el directorio puede mostrar (queryset de `Empresa`, sin duplicados).

    Equivale a `FichaMega.activo and tienda_abierta(empresa)`: empresa activa, con suscripción no vencida
    (`acceso_activo`) y con el módulo `tienda` en su plan, comparado sin distinguir mayúsculas
    (`modulos_del_plan`). Una prueba de paridad las compara en cada caso.
    """
    # Exists (no un join) para que un plan con varios módulos no repita el negocio.
    plan_con_tienda = Exists(
        ModuloSaaS.objects.filter(planes=OuterRef('suscripcion__plan_id'), codigo__iexact=MODULO_TIENDA))
    return (Empresa.objects
            .filter(activa=True, ficha_mega__activo=True, suscripcion__fecha_vencimiento__gt=timezone.now())
            .filter(plan_con_tienda))


def estado_horario(empresa, ahora=None):
    """ABIERTO, CERRADO o NO_DISPONIBLE (el negocio nunca guardó/confirmó su horario). No escribe nada."""
    ajustes = getattr(empresa, 'ajustes_tienda', None)
    if ajustes is None or ajustes.horario_confirmado_en is None:
        return NO_DISPONIBLE   # el horario por defecto no es un dato del negocio
    return ABIERTO if HorarioAtencion.esta_abierto(empresa, ahora or timezone.now()) else CERRADO


def _abierto_ahora(ahora):
    """Expresión SQL (por negocio): el horario confirmado dice que atiende en `ahora`.

    Misma regla que `HorarioAtencion.esta_abierto` (apertura <= hora < cierre, día abierto, hora local) y que
    `estado_horario`: sin horario confirmado nunca es verdadera, y un día sin fila usa el horario inicial del
    modelo, como `HorarioAtencion.semana(crear=False)`. Una prueba de paridad las compara.
    """
    local = timezone.localtime(ahora)
    hora = local.time()
    hoy = HorarioAtencion.objects.filter(empresa=OuterRef('pk'), dia_semana=local.weekday())
    abierto = Q(Exists(hoy.filter(abierto=True, apertura__lte=hora, cierre__gt=hora)))
    if HorarioAtencion.APERTURA_DEFECTO <= hora < HorarioAtencion.CIERRE_DEFECTO:
        abierto |= ~Q(Exists(hoy))
    confirmado = Q(Exists(AjustesTienda.objects.filter(empresa=OuterRef('pk'), horario_confirmado_en__isnull=False)))
    return models.ExpressionWrapper(confirmado & abierto, output_field=models.BooleanField())


def con_datos(negocios, ahora=None):
    """Anota en un queryset de `Empresa` lo que muestra cada tarjeta, todo en la MISMA consulta de la página.

    `horario_confirmado` y `abierto_ahora` (estado del horario), `resenas_cantidad` y `resenas_promedio`
    (reseñas visibles, igual que `resenas.servicio.resumen`) y los datos de las insignias (`insignias.anotar`).
    """
    ahora = ahora or timezone.now()
    visibles_de_la_empresa = Resena.objects.filter(empresa=OuterRef('pk'), visible=True).order_by().values('empresa')
    return insignias.anotar(negocios).annotate(
        horario_confirmado=Exists(AjustesTienda.objects.filter(
            empresa=OuterRef('pk'), horario_confirmado_en__isnull=False)),
        abierto_ahora=_abierto_ahora(ahora),
        resenas_cantidad=Coalesce(
            Subquery(visibles_de_la_empresa.annotate(n=Count('id')).values('n'), output_field=IntegerField()), 0),
        resenas_promedio=Subquery(visibles_de_la_empresa.annotate(p=Avg('estrellas')).values('p'),
                                  output_field=models.FloatField()),
    )


def estado_anotado(empresa):
    """ABIERTO, CERRADO o NO_DISPONIBLE de una empresa ya anotada con `con_datos()` (sin consultas)."""
    if not empresa.horario_confirmado:
        return NO_DISPONIBLE
    return ABIERTO if empresa.abierto_ahora else CERRADO


def limpiar_busqueda(texto):
    """Texto del buscador sin espacios sobrantes ni caracteres de control, y de largo acotado."""
    texto = ''.join(c for c in (texto or '') if c.isprintable())
    return texto.strip()[:MAX_BUSQUEDA]


def categorias():
    """Categorías activas, en su orden, cada una con `.total` de negocios visibles."""
    totales = dict(visibles().filter(ficha_mega__categoria__isnull=False)
                   .values_list('ficha_mega__categoria_id').annotate(total=Count('pk')))
    lista = list(CategoriaMega.objects.filter(activa=True))
    for categoria in lista:
        categoria.total = totales.get(categoria.pk, 0)
    return lista


def buscar(texto='', categoria=None, abierto_ahora=False, ahora=None):
    """Negocios visibles (con ficha y categoría ya cargadas y los datos de `con_datos()`), por nombre.

    Se filtran por texto, categoría y, con `abierto_ahora`, solo los que atienden en este momento según su
    horario confirmado (los cerrados y los sin horario confirmado quedan fuera).
    """
    negocios = con_datos(visibles().select_related('ficha_mega__categoria'), ahora).order_by('nombre', 'id')
    if abierto_ahora:
        negocios = negocios.filter(horario_confirmado=True, abierto_ahora=True)
    if categoria is not None:
        negocios = negocios.filter(ficha_mega__categoria=categoria)
    texto = limpiar_busqueda(texto)
    if texto:
        negocios = negocios.filter(
            Q(nombre__icontains=texto) | Q(ficha_mega__descripcion_corta__icontains=texto)
            | Q(ficha_mega__categoria__nombre__icontains=texto, ficha_mega__categoria__activa=True))
    return negocios
