"""Activación de negocios en el mega sistema: una sola función por regla compartida (plan §2.1).

- `faltantes(empresa)`: lo que le falta al negocio para poder activarse. La usan `cambiar` y la ficha.
- `con_faltantes(empresas)`: la misma regla como anotación SQL para la lista (sin una consulta por negocio).
- `cambiar(empresa, usuario, activo, motivo)`: único camino que modifica `FichaMega.activo`.
- `cambiar_directorio(usuario, publico, motivo)`: único camino que modifica `AjustesMega.publico`.
- `cambiar_registro(usuario, abierto, motivo)`: único camino que modifica `AjustesMega.registro_abierto` (F6).

Faltantes: horario, productos y (F5) ubicación del local en el mapa. Los tres bloquean la activación.
"""
from dataclasses import dataclass, field

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef

from empresas.modulos import tienda_abierta
from empresas.models import AjustesTienda, Empresa
from productos.models import Producto

from .models import AjustesMega, CambioMega, FichaMega, escritura_del_servicio

MENSAJE_FALTANTES = 'Falta completar datos del negocio para activarlo'
MENSAJE_SIN_MOTIVO = 'Escribe el motivo del cambio.'
MENSAJE_SIN_ACCESO = 'El negocio no tiene acceso activo o su plan no incluye la tienda en línea.'
MENSAJE_YA_ACTIVO = 'El negocio ya está activo en el mega sistema.'
MENSAJE_YA_INACTIVO = 'El negocio ya está desactivado en el mega sistema.'
MENSAJE_DIRECTORIO_YA_ABIERTO = 'El directorio ya está abierto al público.'
MENSAJE_DIRECTORIO_YA_CERRADO = 'El directorio ya está cerrado al público.'
MENSAJE_REGISTRO_YA_ABIERTO = 'El registro de compradores ya está abierto.'
MENSAJE_REGISTRO_YA_CERRADO = 'El registro de compradores ya está cerrado.'
MENSAJE_SIMULTANEO = ('Otro cambio simultáneo en este negocio impidió completar la operación. '
                      'Revisa el historial e inténtalo de nuevo.')

# (código, texto que ve el superadmin en la ficha), en el orden en que se muestran.
TEXTOS_FALTANTES = (
    ('horario', 'Falta confirmar el horario de atención'),
    ('productos', 'Falta al menos un producto disponible con existencias'),
    ('ubicacion', 'Falta cargar la ubicación del negocio en el mapa'),
)


def _tiene_horario():
    # Mismo criterio que la guía de configuración: solo cuenta cuando el dueño GUARDA los horarios.
    return Exists(AjustesTienda.objects.filter(empresa=OuterRef('pk'), horario_confirmado_en__isnull=False))


def _tiene_productos():
    # Vendible = disponible y con al menos una unidad (igual que la venta en caja y la tienda).
    return Exists(Producto.objects.filter(empresa=OuterRef('pk'), estado='disponible', stock__gte=1))


def _tiene_ubicacion():
    # F5: la ficha guarda el par completo (latitud y longitud) o nada; sin ficha tampoco hay ubicación.
    return Exists(FichaMega.objects.filter(
        empresa=OuterRef('pk'), latitud__isnull=False, longitud__isnull=False))


def con_faltantes(empresas):
    """Anota `tiene_horario`, `tiene_productos` y `tiene_ubicacion` en un queryset de Empresa (única definición SQL)."""
    return empresas.annotate(tiene_horario=_tiene_horario(), tiene_productos=_tiene_productos(),
                             tiene_ubicacion=_tiene_ubicacion())


def lista_de_faltantes(tiene_horario, tiene_productos, tiene_ubicacion):
    presentes = {'horario': tiene_horario, 'productos': tiene_productos, 'ubicacion': tiene_ubicacion}
    return [{'codigo': codigo, 'texto': texto} for codigo, texto in TEXTOS_FALTANTES if not presentes[codigo]]


def faltantes(empresa):
    """Lista de {'codigo', 'texto'} de lo que falta a `empresa` (y solo a ella); vacía si está completa."""
    fila = (con_faltantes(Empresa.objects.filter(pk=empresa.pk))
            .values('tiene_horario', 'tiene_productos', 'tiene_ubicacion').get())
    return lista_de_faltantes(fila['tiene_horario'], fila['tiene_productos'], fila['tiene_ubicacion'])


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


def _ajustes_bloqueados():
    """Fila única de `AjustesMega` bloqueada (la crea cerrada si no existe; crearla cerrada no es un cambio).

    Si dos peticiones la crean a la vez, la que pierde recibe `IntegrityError`: se ignora y se relee la fila ganadora.
    Devuelve (ajustes, creada); `ajustes` es None si aun así no hay fila (la otra petición se revirtió).
    """
    creada = False
    try:
        with transaction.atomic():
            creada = AjustesMega.objects.get_or_create(pk=1)[1]
    except IntegrityError:
        pass
    return AjustesMega.objects.select_for_update().filter(pk=1).first(), creada


def cambiar_directorio(usuario, publico, motivo):
    """Abre (`publico=True`) o cierra el directorio al público y agrega el `CambioMega`, todo en una transacción.

    El motivo es obligatorio. Si el directorio ya está en ese estado no escribe nada ni registra nada.
    """
    motivo = (motivo or '').strip()
    if not motivo:
        return Resultado(False, MENSAJE_SIN_MOTIVO)
    publico = bool(publico)
    try:
        with transaction.atomic():
            # Se bloquea la fila ANTES de mirar el estado: dos POST simultáneos se serializan y solo uno registra.
            ajustes, creada = _ajustes_bloqueados()
            if ajustes is None:
                return Resultado(False, MENSAJE_SIMULTANEO)
            if ajustes.publico == publico:
                if creada:
                    transaction.set_rollback(True)  # un intento sin efecto no deja ni la fila de ajustes
                return Resultado(False, MENSAJE_DIRECTORIO_YA_ABIERTO if publico else MENSAJE_DIRECTORIO_YA_CERRADO)
            with escritura_del_servicio():
                ajustes.publico = publico
                ajustes.save(update_fields=['publico', 'actualizado_en'])
                cambio = CambioMega.objects.create(
                    empresa=None, empresa_nombre=CambioMega.NOMBRE_DEL_DIRECTORIO, empresa_slug='',
                    usuario=usuario, usuario_nombre=(usuario.get_username() if usuario else '')[:150],
                    accion='abrir_directorio' if publico else 'cerrar_directorio', motivo=motivo)
    except IntegrityError:
        return Resultado(False, MENSAJE_SIMULTANEO)
    return Resultado(True, 'Directorio abierto al público.' if publico else 'Directorio cerrado al público.',
                     cambio=cambio)


def cambiar_registro(usuario, abierto, motivo):
    """Abre (`abierto=True`) o cierra el registro global de compradores (F6) y agrega el `CambioMega`.

    Mismas garantías que `cambiar_directorio`: motivo obligatorio, fila bloqueada antes de mirar el estado, y un
    intento sin efecto no escribe nada. F6 no ofrece pantalla para abrirlo: solo este servicio.
    """
    motivo = (motivo or '').strip()
    if not motivo:
        return Resultado(False, MENSAJE_SIN_MOTIVO)
    abierto = bool(abierto)
    try:
        with transaction.atomic():
            ajustes, creada = _ajustes_bloqueados()
            if ajustes is None:
                return Resultado(False, MENSAJE_SIMULTANEO)
            if ajustes.registro_abierto == abierto:
                if creada:
                    transaction.set_rollback(True)
                return Resultado(False, MENSAJE_REGISTRO_YA_ABIERTO if abierto else MENSAJE_REGISTRO_YA_CERRADO)
            with escritura_del_servicio():
                ajustes.registro_abierto = abierto
                ajustes.save(update_fields=['registro_abierto', 'actualizado_en'])
                cambio = CambioMega.objects.create(
                    empresa=None, empresa_nombre=CambioMega.NOMBRE_DEL_REGISTRO, empresa_slug='',
                    usuario=usuario, usuario_nombre=(usuario.get_username() if usuario else '')[:150],
                    accion='abrir_registro' if abierto else 'cerrar_registro', motivo=motivo)
    except IntegrityError:
        return Resultado(False, MENSAJE_SIMULTANEO)
    return Resultado(True, 'Registro de compradores abierto.' if abierto else 'Registro de compradores cerrado.',
                     cambio=cambio)
