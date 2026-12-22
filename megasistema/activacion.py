"""Activación de negocios en el mega sistema: una sola función por regla compartida (plan §2.1).

- `faltantes(empresa)`: lo que le falta al negocio para poder activarse. La usan `cambiar` y la ficha.
- `con_faltantes(empresas)`: la misma regla como anotación SQL para la lista (sin una consulta por negocio).
- `cambiar(empresa, usuario, activo, motivo)`: único camino que modifica `FichaMega.activo`.

Faltantes en F1: horario y productos. La ubicación del local queda para F5.
"""
from dataclasses import dataclass, field

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef

from empresas.modulos import tienda_abierta
from empresas.models import AjustesTienda, Empresa
from productos.models import Producto

from .models import CambioMega, FichaMega, escritura_del_servicio

MENSAJE_FALTANTES = 'Falta completar datos del negocio para activarlo'
MENSAJE_SIN_MOTIVO = 'Escribe el motivo del cambio.'
MENSAJE_SIN_ACCESO = 'El negocio no tiene acceso activo o su plan no incluye la tienda en línea.'
MENSAJE_YA_ACTIVO = 'El negocio ya está activo en el mega sistema.'
MENSAJE_YA_INACTIVO = 'El negocio ya está desactivado en el mega sistema.'
MENSAJE_SIMULTANEO = ('Otro cambio simultáneo en este negocio impidió completar la operación. '
                      'Revisa el historial e inténtalo de nuevo.')

# (código, texto que ve el superadmin en la ficha), en el orden en que se muestran.
TEXTOS_FALTANTES = (
    ('horario', 'Falta confirmar el horario de atención'),
    ('productos', 'Falta al menos un producto disponible con existencias'),
)


def _tiene_horario():
    # Mismo criterio que la guía de configuración: solo cuenta cuando el dueño GUARDA los horarios.
    return Exists(AjustesTienda.objects.filter(empresa=OuterRef('pk'), horario_confirmado_en__isnull=False))


def _tiene_productos():
    # Vendible = disponible y con al menos una unidad (igual que la venta en caja y la tienda).
    return Exists(Producto.objects.filter(empresa=OuterRef('pk'), estado='disponible', stock__gte=1))


def con_faltantes(empresas):
    """Anota `tiene_horario` y `tiene_productos` en un queryset de Empresa (única definición SQL de la regla)."""
    return empresas.annotate(tiene_horario=_tiene_horario(), tiene_productos=_tiene_productos())


def lista_de_faltantes(tiene_horario, tiene_productos):
    presentes = {'horario': tiene_horario, 'productos': tiene_productos}
    return [{'codigo': codigo, 'texto': texto} for codigo, texto in TEXTOS_FALTANTES if not presentes[codigo]]


def faltantes(empresa):
    """Lista de {'codigo', 'texto'} de lo que falta a `empresa` (y solo a ella); vacía si está completa."""
    fila = (con_faltantes(Empresa.objects.filter(pk=empresa.pk))
            .values('tiene_horario', 'tiene_productos').get())
    return lista_de_faltantes(fila['tiene_horario'], fila['tiene_productos'])


@dataclass
class Resultado:
    ok: bool
    mensaje: str
    faltantes: list = field(default_factory=list)
    cambio: CambioMega | None = None


def _plan_nombre(empresa):
    suscripcion = getattr(empresa, 'suscripcion', None)
    plan = getattr(suscripcion, 'plan', None) if suscripcion else None
    return plan.nombre if plan else ''


def _ficha_bloqueada(empresa):
    """Ficha de `empresa` con la fila bloqueada (la crea inactiva si no existe; crearla inactiva no es un cambio).

    Si dos peticiones la crean a la vez, la que pierde recibe `IntegrityError`: se ignora y se relee la fila ganadora.
    Devuelve (ficha, creada). `ficha` es None si, aun así, no hay fila (la otra petición se revirtió):
    el llamador pide reintentar. `creada` es True solo si esta petición la creó.
    """
    creada = False
    try:
        with transaction.atomic():
            creada = FichaMega.objects.get_or_create(empresa=empresa)[1]
    except IntegrityError:
        pass
    return FichaMega.objects.select_for_update().filter(empresa=empresa).first(), creada


def cambiar(empresa, usuario, activo, motivo):
    """Activa o desactiva `empresa` en el mega sistema y agrega el `CambioMega`, todo en una transacción.

    Para ACTIVAR exige acceso a la tienda (`tienda_abierta`) y que no falte nada; si no se cumple, no cambia
    nada y no registra nada. Desactivar no pide datos. El motivo es obligatorio en ambos casos.
    """
    motivo = (motivo or '').strip()
    if not motivo:
        return Resultado(False, MENSAJE_SIN_MOTIVO)
    activo = bool(activo)
    try:
        with transaction.atomic():
            # Primero se crea (inactiva) o se bloquea la ficha y DESPUÉS se mira el estado: así dos POST
            # simultáneos sobre un negocio nuevo se serializan en la misma fila y solo uno registra el cambio.
            ficha, creada = _ficha_bloqueada(empresa)
            if ficha is None:
                return Resultado(False, MENSAJE_SIMULTANEO)
            if ficha.activo == activo:
                if creada:
                    transaction.set_rollback(True)  # un intento sin efecto no deja ni la ficha vacía
                return Resultado(False, MENSAJE_YA_ACTIVO if activo else MENSAJE_YA_INACTIVO)
            if activo:
                if not tienda_abierta(empresa):
                    if creada:
                        transaction.set_rollback(True)  # un intento bloqueado no deja ni la ficha vacía
                    return Resultado(False, MENSAJE_SIN_ACCESO)
                pendientes = faltantes(empresa)
                if pendientes:
                    if creada:
                        transaction.set_rollback(True)
                    return Resultado(False, MENSAJE_FALTANTES, faltantes=pendientes)
            # Solo este bloque habilita escribir `activo` y agregar el `CambioMega` (ver models.escritura_del_servicio).
            with escritura_del_servicio():
                ficha.activo = activo
                ficha.save(update_fields=['activo', 'actualizado_en'])
                cambio = CambioMega.objects.create(
                    empresa=empresa, empresa_nombre=empresa.nombre, empresa_slug=empresa.slug,
                    usuario=usuario, usuario_nombre=(usuario.get_username() if usuario else '')[:150],
                    accion='activar' if activo else 'desactivar', motivo=motivo,
                    plan_nombre=_plan_nombre(empresa)[:50])
    except IntegrityError:
        return Resultado(False, MENSAJE_SIMULTANEO)
    return Resultado(True, 'Negocio activado en el mega sistema.' if activo
                     else 'Negocio desactivado del mega sistema.', cambio=cambio)
