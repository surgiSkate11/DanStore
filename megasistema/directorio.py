"""Mega sistema F2: reglas del directorio público (plan §2.2). Solo lectura: mirar el directorio no escribe nada.

- `visibles()`: la única consulta de qué negocios aparecen. Es `FichaMega.activo` más el equivalente SQL de
  `empresas.modulos.tienda_abierta` (los negocios que pierden acceso desaparecen solos, sin escribir nada).
- `estado_horario()`: abierto / cerrado / horario no disponible, sin crear filas ni usar el horario por defecto.
- `categorias()` y `buscar()`: lo que muestran el inicio y las páginas de categoría.
"""
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from empresas.models import Empresa, HorarioAtencion
from empresas.modulos import MODULO_TIENDA
from usuarios.models import ModuloSaaS

from .models import CategoriaMega

POR_PAGINA = 12      # el horario y el resumen de reseñas se consultan por negocio: se acota la página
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


def buscar(texto='', categoria=None):
    """Negocios visibles (con ficha, categoría y ajustes ya cargados), por nombre, filtrados por texto y categoría."""
    negocios = visibles().select_related('ficha_mega__categoria', 'ajustes_tienda').order_by('nombre', 'id')
    if categoria is not None:
        negocios = negocios.filter(ficha_mega__categoria=categoria)
    texto = limpiar_busqueda(texto)
    if texto:
        negocios = negocios.filter(
            Q(nombre__icontains=texto) | Q(ficha_mega__descripcion_corta__icontains=texto)
            | Q(ficha_mega__categoria__nombre__icontains=texto, ficha_mega__categoria__activa=True))
    return negocios
