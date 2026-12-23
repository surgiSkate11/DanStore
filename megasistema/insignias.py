"""Mega sistema F9: insignias del directorio, verificables con datos reales (S13 de odd/tasks/mega-m1.md).

Una insignia solo se muestra si un dato del negocio la respalda; si no se puede comprobar, no existe.
Se calculan para toda la página con `anotar()` (una sola consulta con subconsultas `Exists`) y `de()` las
lee sin tocar la base de datos. Cada una trae una ayuda corta que explica qué significa.

| Insignia                        | Dato que la respalda                                                              |
|---------------------------------|-----------------------------------------------------------------------------------|
| Precio del local, sin recargo   | Siempre: el pedido guarda `Producto.precio` tal cual (`ventas/pedidos.py`).        |
| Stock real                      | Al menos un producto disponible, con existencias y con precio: lo único que la     |
|                                 | tienda deja pedir, y cada pedido confirmado descuenta el stock (`ventas/pedidos.py`).|
| Reseñas verificadas             | Al menos una reseña visible; solo se crea desde un pedido recibido (`resenas.servicio`).|
| Retiro sin costo                | `AjustesTienda.retiro_activo`; el retiro fija envío 0 (`ventas/views_pedidos.py`).  |
| Premios del negocio             | Programa de referidos `activo`, con un nivel activo y el módulo en el plan          |
|                                 | (misma regla que `referidos.servicio.programa_activo`).                            |
"""
from dataclasses import dataclass

from django.db.models import Exists, OuterRef

from empresas.models import AjustesTienda
from productos.models import Producto
from referidos.models import NivelReferido, ProgramaReferidos
from resenas.models import Resena
from usuarios.models import ModuloSaaS

MODULO_REFERIDOS = 'referidos'

PRECIO_LOCAL = 'precio_local'
STOCK_REAL = 'stock_real'
RESENAS_VERIFICADAS = 'resenas_verificadas'
RETIRO_SIN_COSTO = 'retiro_sin_costo'
PREMIOS = 'premios'


@dataclass(frozen=True)
class Insignia:
    codigo: str
    texto: str
    ayuda: str
    icono: str     # nombre de un icono de Bootstrap Icons (solo adorno; el texto es lo que cuenta)


_PRECIO = Insignia(
    PRECIO_LOCAL, 'Precio del local, sin recargo',
    'Pagas el precio que fija el negocio: la plataforma no le suma recargo al producto. '
    'El envío a domicilio, si lo eliges, se cobra aparte.', 'tag')
_STOCK = Insignia(
    STOCK_REAL, 'Stock real',
    'Los productos que ves tienen existencias: el sistema descuenta el inventario con cada pedido y no te deja '
    'pedir más de lo que hay.', 'box-seam')
_RESENAS = Insignia(
    RESENAS_VERIFICADAS, 'Reseñas verificadas',
    'Tiene reseñas publicadas, y solo se puede reseñar un pedido que el cliente ya recibió en esta tienda.',
    'patch-check')
_RETIRO = Insignia(
    RETIRO_SIN_COSTO, 'Retiro sin costo',
    'Puedes recoger tu pedido en el local sin pagar envío.', 'shop')
_PREMIOS = Insignia(
    PREMIOS, 'Premios del negocio',
    'Tiene un programa de referidos activo: si recomiendas el negocio, puedes ganar premios.', 'gift')

# Campo anotado → insignia, en el orden en que se muestran (la del precio va primero y siempre).
_ANOTADAS = (
    ('ins_stock', _STOCK),
    ('ins_resenas', _RESENAS),
    ('ins_retiro', _RETIRO),
    ('ins_premios', _PREMIOS),
)


def anotar(empresas):
    """Anota en un queryset de `Empresa` los datos de cada insignia (una sola consulta, sin una por negocio)."""
    premios_en_el_plan = Exists(
        ModuloSaaS.objects.filter(planes=OuterRef('suscripcion__plan_id'), codigo__iexact=MODULO_REFERIDOS))
    programa_con_premios = Exists(
        ProgramaReferidos.objects.filter(empresa=OuterRef('pk'), estado='activo').filter(
            Exists(NivelReferido.objects.filter(programa=OuterRef('pk'), activo=True))))
    return empresas.annotate(
        # Lo que la tienda deja pedir: disponible, con existencias y con precio (ventas/pedidos.py:_productos_del_pedido).
        ins_stock=Exists(Producto.objects.filter(
            empresa=OuterRef('pk'), estado='disponible', stock__gte=1, precio__gt=0)),
        ins_resenas=Exists(Resena.objects.filter(empresa=OuterRef('pk'), visible=True)),
        # Sin fila de ajustes no se afirma nada: el valor por defecto no es un dato que el negocio haya guardado.
        ins_retiro=Exists(AjustesTienda.objects.filter(empresa=OuterRef('pk'), retiro_activo=True)),
        ins_premios=programa_con_premios & premios_en_el_plan,
    )


def de(empresa):
    """Insignias de una empresa ya anotada con `anotar()`. La del precio va primera; el resto, solo si hay dato."""
    return [_PRECIO] + [insignia for campo, insignia in _ANOTADAS if getattr(empresa, campo)]
