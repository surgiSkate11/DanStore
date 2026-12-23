"""Vínculo del comprador con su cuenta de cada negocio (F7). Una función por regla; las vistas y el checkout solo llaman.

Qué hay aquí
- `enlazar_en_pedido(comprador, empresa, acepto_compartir, venta=None)`: primer pedido del comprador en un negocio.
- `enlazar_cuenta_existente(comprador, empresa, usuario, password, acepto)`: cuenta del negocio que ya existía; solo con
  SUS credenciales.
- `revocar(comprador, vinculo)`: desvincular un negocio (F8); retira también sus promociones. `revocar_promociones(comprador, vinculo)`: retira las
  promociones y sorteos que el comprador aceptó en ese negocio.
- `casilla_html(request, empresa)` / `{% casilla_enlace_negocio empresa %}`: la casilla (sin premarcar) para el checkout.
- `enlazar_desde_pedido(request, venta)`: el gancho de una sola línea para el checkout.
- `cuenta_vinculada(request, empresa)`, `pedidos_del_comprador(comprador)`, `negocios_vinculados(comprador)`.

Cómo conectarlo al checkout (lo hace quien integre P2; este módulo NO edita `ventas` ni `templates/tienda/**`)
1. En la plantilla del checkout de la tienda: `{% load megasistema_enlace %}` y, dentro del formulario del pedido,
   `{% casilla_enlace_negocio empresa %}`. Dibuja el aviso «Se compartirá tu nombre, correo y teléfono con {negocio}
   para tu pedido.» y una casilla SIN marcar llamada `compartir_con_negocio`; no dibuja nada si no corresponde (sin
   comprador con sesión, negocio sin tienda abierta o ya vinculado; el interruptor del registro no la afecta). Si el pedido se
   manda con `fetch`/`FormData`, hay que agregar ese campo cuando la casilla esté marcada.
2. En `ventas.views_pedidos.pedido_crear`, justo después de `venta = crear_pedido_tienda(...)` (antes de
   `_respuesta_pedido`): `enlace.enlazar_desde_pedido(request, venta)`. No lanza nunca (el pedido ya existe). Si el
   resultado trae `estado == enlace.REQUIERE_CREDENCIALES`, el JSON del pedido puede ofrecer `url_credenciales`.
   Con casilla crea la cuenta del negocio y el vínculo y deja `venta.cuenta_cliente`; sin casilla no crea nada y el
   pedido sigue como invitado; si el comprador ya estaba vinculado, liga el pedido a su cuenta sin pedir la casilla.
3. Para que el comprador ya vinculado compre «con su cuenta» sin ingresar a la tienda, `clientes.cuentas.
   cuenta_de_la_sesion` puede caer a `enlace.cuenta_vinculada(request, empresa)` cuando no hay sesión de la tienda.

Nada de esto lee ni escribe `clientes.Cliente`. De la cuenta del comprador solo viajan nombre, correo y teléfono.
"""
import logging
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.db.models import F
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from clientes import consentimientos as consentimientos_tienda
from clientes.cuentas import autenticar, crear_cuenta
from clientes.models import CuentaCliente
from empresas.modulos import tienda_abierta
from ventas.models import Venta

from . import compradores, consentimientos
from .models import Comprador, ConsentimientoComprador, VinculoComprador

logger = logging.getLogger(__name__)

AVISO_COMPARTIR = 'Se compartirá tu nombre, correo y teléfono con {negocio} para tu pedido.'
CAMPO_CASILLA = 'compartir_con_negocio'
MENSAJE_FALLO = 'No pudimos enlazar tu cuenta con esos datos. Revisa los datos con los que ingresas a ese negocio.'
MENSAJE_SIN_CASILLA = 'Marca la casilla para vincular tu cuenta con este negocio.'
MENSAJE_NO_DISPONIBLE = 'Este negocio no está disponible ahora.'
MENSAJE_CUENTA_INACTIVA = 'Tu cuenta en este negocio está desactivada. Contacta al negocio para recuperarla.'
MENSAJE_REQUIERE_CREDENCIALES = ('Ya tienes una cuenta en este negocio. Ingresa con tus datos de ese negocio '
                                 'para vincularla.')
MARCAS_DE_CASILLA = ('on', 'true', '1')

# Estados de `ResultadoEnlace`.
ENLAZADO = 'enlazado'                      # se creó (o reactivó) el vínculo
YA_VINCULADO = 'ya_vinculado'              # ya existía un vínculo vigente
SIN_CONSENTIMIENTO = 'sin_consentimiento'  # no marcó la casilla: no se creó nada
REQUIERE_CREDENCIALES = 'requiere_credenciales'  # el negocio ya tiene una cuenta con ese correo: no se enlaza sola
NO_DISPONIBLE = 'no_disponible'            # el negocio no tiene la tienda abierta
CUENTA_INACTIVA = 'cuenta_inactiva'      # la cuenta del negocio está desactivada: ni se reactiva ni liga pedidos
RECHAZADO = 'rechazado'                    # credenciales incorrectas o cuenta que no se puede enlazar (mensaje genérico)
SIN_COMPRADOR = 'sin_comprador'            # el gancho no encontró un comprador con sesión (o el registro está cerrado)
ERROR = 'error'                            # el gancho atrapó un fallo inesperado (el pedido sigue en pie)


@dataclass
class ResultadoEnlace:
    estado: str
    mensaje: str = ''
    vinculo: 'VinculoComprador | None' = None
    cuenta: 'CuentaCliente | None' = None
    url_credenciales: str = ''

    @property
    def ok(self):
        return self.estado in (ENLAZADO, YA_VINCULADO)


# ── Lecturas ────────────────────────────────────────────────────────────────────────────────────────────────────

def vinculo_activo(comprador, empresa):
    """El vínculo vigente (no revocado) del comprador con ese negocio, o None."""
    return (VinculoComprador.objects.select_related('cuenta')
            .filter(comprador=comprador, empresa=empresa, cuenta__isnull=False, revocado_en__isnull=True).first())


def cuenta_vinculada(request, empresa):
    """La CuentaCliente de ESE negocio ligada al comprador con sesión (vínculo vigente y cuenta activa), o None."""
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None:
        return None
    vinculo = vinculo_activo(comprador, empresa)
    return vinculo.cuenta if vinculo is not None and vinculo.cuenta.activa else None


def pedidos_del_comprador(comprador):
    """Pedidos de las cuentas VINCULADAS y NO revocadas del comprador, de todos sus negocios (solo lectura).

    La misma condición exige que el pedido sea del negocio del vínculo: ni un vínculo revocado, ni un pedido de otro
    negocio, ni nada de otro comprador pasan por aquí.
    """
    return (Venta.objects
            .filter(cuenta_cliente__vinculo_comprador__comprador=comprador,
                    cuenta_cliente__vinculo_comprador__revocado_en__isnull=True,
                    empresa=F('cuenta_cliente__vinculo_comprador__empresa'))
            .select_related('empresa').order_by('-fecha', '-id'))


def negocios_vinculados(comprador):
    """Vínculos vigentes del comprador, con su negocio (solo sus propios)."""
    return (VinculoComprador.objects.select_related('empresa', 'cuenta')
            .filter(comprador=comprador, revocado_en__isnull=True, empresa__isnull=False, cuenta__isnull=False)
            .order_by('empresa__nombre'))


# ── Escrituras ──────────────────────────────────────────────────────────────────────────────────────────────────

def _comprador_valido(comprador):
    """Se mira en la base, no en la instancia: una cuenta desactivada o eliminada no enlaza."""
    return bool(comprador is not None and comprador.pk and Comprador.objects.filter(
        pk=comprador.pk, activo=True, verificado_en__isnull=False, eliminado_en__isnull=True).exists())


def _ligar_pedido(venta, cuenta):
    """Deja el pedido recién creado a nombre de la cuenta. Solo si es un pedido de la tienda, de ESE negocio y sin cuenta."""
    if venta is None or venta.canal != 'tienda' or venta.empresa_id != cuenta.empresa_id:
        return
    actualizados = Venta.objects.filter(pk=venta.pk, empresa_id=cuenta.empresa_id, canal='tienda',
                                        cuenta_cliente__isnull=True).update(cuenta_cliente=cuenta)
    if actualizados:
        venta.cuenta_cliente = cuenta


def _crear_o_reactivar(comprador, empresa):
    """Dentro de una transacción. Devuelve (vinculo, cuenta) o None si el negocio ya tiene una cuenta con ese correo."""
    existente = (CuentaCliente.objects.select_for_update()
                 .filter(empresa=empresa, email__iexact=comprador.email).first())
    if existente is None:
        # Solo nombre, correo y teléfono (recortados al largo de la cuenta); sin contraseña propia, sin cédula.
        cuenta = crear_cuenta(empresa, comprador.nombre[:120], (comprador.telefono or '')[:25], comprador.email, None)
        ahora = timezone.now()
        CuentaCliente.objects.filter(pk=cuenta.pk).update(email_verificado_en=ahora)  # ya lo verificó el comprador
        cuenta.email_verificado_en = ahora
        vinculo = VinculoComprador.objects.create(comprador=comprador, cuenta=cuenta)
        return vinculo, cuenta
    previo = VinculoComprador.objects.select_for_update().filter(cuenta=existente).first()
    if previo is None or previo.comprador_id != comprador.pk:
        return None  # cuenta del negocio de otra persona (o de caja): solo se enlaza con sus credenciales
    if not existente.activa:
        return CUENTA_INACTIVA  # el negocio la desactivó: no se reactiva el vínculo
    previo.revocado_en = None  # vínculo revocado del propio comprador: se reutiliza la misma cuenta
    previo.save(update_fields=['revocado_en'])
    return previo, existente


def enlazar_en_pedido(comprador, empresa, acepto_compartir, venta=None):
    """Primer pedido del comprador en un negocio: crea su cuenta en ese negocio, el vínculo y el consentimiento.

    Solo con `acepto_compartir is True` (la casilla por negocio, sin premarcar, con el aviso «Se compartirá tu nombre,
    correo y teléfono con {negocio} para tu pedido.»). Sin casilla no crea nada y el pedido sigue como invitado.
    Copia SOLO nombre, correo y teléfono. Si el negocio ya tiene una cuenta con ese correo NO la enlaza: devuelve
    `REQUIERE_CREDENCIALES` con la dirección de la pantalla donde se ingresa con las credenciales de ese negocio
    (`enlazar_cuenta_existente`). `venta` (opcional) es el pedido recién creado: se deja a nombre de la cuenta.
    Dónde llamarlo: ver el docstring del módulo (normalmente a través de `enlazar_desde_pedido`).
    """
    if not _comprador_valido(comprador):
        return ResultadoEnlace(RECHAZADO, MENSAJE_FALLO)
    if not tienda_abierta(empresa):
        return ResultadoEnlace(NO_DISPONIBLE, MENSAJE_NO_DISPONIBLE)
    vinculo = vinculo_activo(comprador, empresa)
    inactiva = ResultadoEnlace(CUENTA_INACTIVA, MENSAJE_CUENTA_INACTIVA)
    if vinculo is not None:  # el consentimiento ya existe: el pedido se liga sin volver a preguntar
        if not vinculo.cuenta.activa:
            return inactiva
        _ligar_pedido(venta, vinculo.cuenta)
        return ResultadoEnlace(YA_VINCULADO, vinculo=vinculo, cuenta=vinculo.cuenta)
    if acepto_compartir is not True:
        return ResultadoEnlace(SIN_CONSENTIMIENTO)
    requiere = ResultadoEnlace(REQUIERE_CREDENCIALES, MENSAJE_REQUIERE_CREDENCIALES,
                               url_credenciales=reverse('comprador_enlazar', args=[empresa.slug]))
    try:
        with transaction.atomic():
            creado = _crear_o_reactivar(comprador, empresa)
            if creado is None:
                return requiere
            if creado == CUENTA_INACTIVA:
                return inactiva
            vinculo, cuenta = creado
            consentimientos.otorgar(comprador, ConsentimientoComprador.ENLACE_NEGOCIO, vinculo=vinculo)
    except IntegrityError:  # otra petición creó la cuenta o el vínculo en el mismo instante
        vinculo = vinculo_activo(comprador, empresa)
        if vinculo is None:
            return requiere
        if not vinculo.cuenta.activa:
            return inactiva
        _ligar_pedido(venta, vinculo.cuenta)
        return ResultadoEnlace(YA_VINCULADO, vinculo=vinculo, cuenta=vinculo.cuenta)
    _ligar_pedido(venta, cuenta)
    return ResultadoEnlace(ENLAZADO, vinculo=vinculo, cuenta=cuenta)


def enlazar_cuenta_existente(comprador, empresa, usuario, password, acepto):
    """Vincula una cuenta que el negocio YA tenía, solo si el comprador ingresa con las credenciales de ESE negocio.

    Verifica con `clientes.cuentas.autenticar` (cédula o correo + contraseña, la misma de la tienda); solo entonces
    crea el vínculo y el consentimiento. Cualquier fallo (credenciales malas, cuenta sin contraseña, desactivada,
    de otro negocio, ya vinculada a otra persona) devuelve el mismo mensaje genérico. No cambia ningún dato de la
    cuenta ni del comprador. Quien llama debe aplicar el límite de intentos (la vista lo hace).
    """
    if not _comprador_valido(comprador):
        return ResultadoEnlace(RECHAZADO, MENSAJE_FALLO)
    if acepto is not True:
        return ResultadoEnlace(SIN_CONSENTIMIENTO, MENSAJE_SIN_CASILLA)
    if not tienda_abierta(empresa):
        return ResultadoEnlace(NO_DISPONIBLE, MENSAJE_NO_DISPONIBLE)
    verificada = autenticar(empresa, usuario, password)
    rechazo = ResultadoEnlace(RECHAZADO, MENSAJE_FALLO)
    if verificada is None:
        return rechazo
    try:
        with transaction.atomic():
            cuenta = CuentaCliente.objects.select_for_update().filter(
                pk=verificada.pk, empresa=empresa, activa=True).first()
            if cuenta is None:
                return rechazo
            propio = VinculoComprador.objects.select_for_update().filter(cuenta=cuenta).first()
            if propio is not None and propio.comprador_id != comprador.pk:
                return rechazo  # esta cuenta es de otro comprador (vigente o revocado)
            activo = vinculo_activo(comprador, empresa)
            if activo is not None:
                if activo.cuenta_id == cuenta.pk:
                    return ResultadoEnlace(YA_VINCULADO, vinculo=activo, cuenta=cuenta)
                return rechazo  # ya tiene OTRA cuenta de este negocio vinculada
            if propio is None:
                propio = VinculoComprador.objects.create(comprador=comprador, cuenta=cuenta)
            else:
                propio.revocado_en = None
                propio.save(update_fields=['revocado_en'])
            consentimientos.otorgar(comprador, ConsentimientoComprador.ENLACE_NEGOCIO, vinculo=propio)
    except IntegrityError:
        return rechazo
    return ResultadoEnlace(ENLAZADO, vinculo=propio, cuenta=cuenta)


def revocar(comprador, vinculo):
    """Desvincula un negocio (F8): retira sus promociones y marca el vínculo y su consentimiento como revocados.

    Todo en una transacción y en este orden: primero las promociones y sorteos vigentes de la cuenta de ese negocio
    (con las funciones públicas de `clientes.consentimientos`, que solo marcan la fecha de revocación), luego el
    vínculo. Si algo falla no queda nada a medias. Solo el dueño del vínculo puede revocarlo. La `CuentaCliente` del
    negocio y sus ventas NO se tocan (son del negocio); solo «Mis pedidos» deja de mostrarlas. Devuelve True si
    revocó y False si no había nada que revocar (vínculo ajeno, inexistente o ya revocado), sin escribir nada.
    """
    if comprador is None or vinculo is None:
        return False
    with transaction.atomic():
        actual = VinculoComprador.objects.select_for_update(of=('self',)).select_related('cuenta').filter(
            pk=vinculo.pk, comprador=comprador, revocado_en__isnull=True).first()
        if actual is None:
            return False
        revocar_promociones(comprador, actual)  # antes de revocar el vínculo: la regla pide un vínculo vigente
        actual.revocado_en = timezone.now()
        actual.save(update_fields=['revocado_en'])
        consentimientos.revocar(comprador, ConsentimientoComprador.ENLACE_NEGOCIO, vinculo=actual)
    vinculo.revocado_en = actual.revocado_en
    return True


def _vinculo_propio_vigente(comprador, vinculo):
    if comprador is None or vinculo is None:
        return None
    return (VinculoComprador.objects.select_related('cuenta')
            .filter(pk=vinculo.pk, comprador=comprador, cuenta__isnull=False, revocado_en__isnull=True).first())


def promociones_vigentes(vinculo):
    """True si la cuenta de ese negocio tiene promociones o sorteos aceptados (consentimiento del negocio, solo lectura)."""
    if vinculo.cuenta is None:  # la cuenta del negocio ya no existe
        return False
    return any(consentimientos_tienda.vigente(vinculo.cuenta, f) for f in consentimientos_tienda.FINALIDADES_COMERCIALES)


def revocar_promociones(comprador, vinculo):
    """Retira las promociones y sorteos aceptados en ESE negocio, con la función pública de `clientes.consentimientos`.

    Solo con un vínculo propio y vigente. No escribe en tablas ajenas: delega en `consentimientos_tienda.revocar`, que
    marca la fecha de revocación. Devuelve True si revocó algo, False si no había nada (o el vínculo no es válido).
    """
    propio = _vinculo_propio_vigente(comprador, vinculo)
    if propio is None:
        return False
    with transaction.atomic():
        resultados = [consentimientos_tienda.revocar(propio.cuenta, f)
                      for f in consentimientos_tienda.FINALIDADES_COMERCIALES]
    return any(resultados)


# ── Piezas para el checkout ─────────────────────────────────────────────────────────────────────────────────────

def casilla_html(request, empresa):
    """HTML de la casilla «compartir con el negocio» (sin premarcar), o '' si no corresponde mostrarla."""
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None or not tienda_abierta(empresa) or vinculo_activo(comprador, empresa) is not None:
        return ''
    return render_to_string('megasistema/_casilla_enlace.html', {
        'campo': CAMPO_CASILLA, 'negocio': empresa.nombre,
        'aviso': AVISO_COMPARTIR.format(negocio=empresa.nombre)})


def _casilla_marcada(post):
    return str(post.get(CAMPO_CASILLA, '')).strip().lower() in MARCAS_DE_CASILLA


def enlazar_desde_pedido(request, venta):
    """El gancho del checkout: lee la casilla del POST y enlaza al comprador con sesión en el negocio DEL PEDIDO.

    Se llama después de crear la venta. El negocio sale de `venta.empresa`, nunca del navegador. No lanza: si algo
    falla devuelve `ERROR` y el pedido sigue como estaba (invitado).
    """
    try:
        comprador = compradores.comprador_de_la_sesion(request)
        if comprador is None:
            return ResultadoEnlace(SIN_COMPRADOR)
        return enlazar_en_pedido(comprador, venta.empresa, _casilla_marcada(request.POST), venta=venta)
    except Exception:  # noqa: BLE001 - el pedido ya existe: un fallo del enlace no puede romperlo
        logger.exception('No se pudo enlazar al comprador con el negocio del pedido %s.', getattr(venta, 'pk', None))
        return ResultadoEnlace(ERROR)
