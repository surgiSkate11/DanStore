"""Servicio de referidos (R1b, S5-S8, S12). El alta del referido, sus eventos y la emisión de premios pasan por aquí.

- Todo se busca SIEMPRE dentro de la empresa: un código de otra tienda responde igual que uno inexistente.
- Los contadores se derivan de las filas `Referido`; `evaluar` emite con `cupones.servicio.emitir` y un `origen_id`
  fijo por referidor, meta (evento y cantidad) y ciclo, así que llamarlo dos veces (o dos eventos a la vez) nunca
  duplica un premio. Si el dueño cambia la META de un nivel es otro logro (decisión del dueño, L10).
- Los ganchos de eventos (`al_verificar_correo`, `al_confirmar_venta`, `al_anular_venta`) nunca rompen el flujo que
  los llama: un fallo se registra y se ignora.
- Nunca se escribe un código, un token, un correo ni una cédula en la auditoría ni en los registros.
"""
import hashlib
import hmac
import logging
import secrets
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import ALFABETO_CODIGO, LARGO_CODIGO, normalizar_codigo
from clientes import registro as registro_cuentas
from clientes.models import CuentaCliente, normalizar_cedula, normalizar_telefono  # noqa: F401 (se reexporta)
from cupones.models import Cupon
from cupones.servicio import CuponError, emitir
from empresas.modulos import empresa_tiene_modulo
from productos.models import Producto
from ventas.auditoria import auditar
from ventas.models import RegistroAuditoria

from . import avisos
from .models import ProgramaReferidos, Referido
from .textos import texto_premio

registro = logging.getLogger(__name__)

MSG_YA_CLIENTE = 'Ya eres cliente de esta tienda: ingresa con tu cuenta.'
MSG_AUTO_REFERIDO = 'No puedes referirte a ti mismo.'
MSG_YA_REFERIDO = 'Esta persona ya fue referida por otro cliente: no se puede cambiar.'
MSG_CODIGO_INVALIDO = 'El código de referido no es válido en esta tienda.'
MSG_PROGRAMA_INACTIVO = 'El programa de referidos no está activo.'
MSG_CUENTA_EXISTENTE_EN_CAJA = 'Ese cliente ya tenía cuenta en la tienda: el código de referido no se aplicó.'
MSG_OTRA_EMPRESA = 'La cuenta no pertenece a esta tienda.'
MOTIVO_LIMITE_DIA = 'Superó el límite de referidos por día.'
MOTIVO_MISMA_HUELLA = 'Mismo dispositivo que el referidor.'


class RegistroRechazado(Exception):
    """El alta del referido no procede; el mensaje está en español y listo para mostrarse."""


# ── Código y programa ───────────────────────────────────────────────────────────────────────────────────────────

def programa_activo(empresa):
    """El programa de la empresa si está `activo` y el plan incluye el módulo; si no, None."""
    if empresa is None or not empresa_tiene_modulo(empresa, 'referidos'):
        return None
    return ProgramaReferidos.objects.filter(empresa=empresa, estado='activo').first()


def codigo_de(cuenta):
    """Código de referido de la cuenta (8 caracteres, único por empresa). Se crea la primera vez que se pide."""
    if cuenta.codigo_referido:
        return cuenta.codigo_referido
    for _ in range(8):
        codigo = ''.join(secrets.choice(ALFABETO_CODIGO) for _ in range(LARGO_CODIGO))
        try:
            with transaction.atomic():
                actual = CuentaCliente.objects.select_for_update().get(pk=cuenta.pk, empresa=cuenta.empresa)
                if actual.codigo_referido:  # otra petición se lo puso mientras tanto
                    cuenta.codigo_referido = actual.codigo_referido
                    return actual.codigo_referido
                actual.codigo_referido = codigo
                actual.save(update_fields=['codigo_referido'])
            cuenta.codigo_referido = codigo
            return codigo
        except IntegrityError:  # el código ya existe en la empresa: se prueba otro
            continue
    raise RuntimeError('No se pudo generar un código de referido único.')


def cuenta_por_codigo(empresa, texto):
    """La cuenta ACTIVA de ESTA empresa con ese código (mayúsculas, espacios y guiones no importan) o None."""
    codigo = normalizar_codigo(texto if isinstance(texto, str) else '')
    if len(codigo) != LARGO_CODIGO or empresa is None:
        return None
    return CuentaCliente.objects.filter(empresa=empresa, codigo_referido=codigo, activa=True).first()


def huella_de(request):
    """Hash de la IP y el navegador (con la clave del sitio): sirve para comparar, no para volver a ver el dato."""
    from tiendita_project.utils import obtener_ip_cliente
    crudo = f"{obtener_ip_cliente(request)}|{request.META.get('HTTP_USER_AGENT', '')[:300]}"
    return hmac.new(settings.SECRET_KEY.encode(), crudo.encode('utf-8', 'replace'), hashlib.sha256).hexdigest()


def recordar_dispositivo(cuenta, huella):
    """Guarda la huella del dispositivo desde el que el cliente comparte su enlace (para comparar sus referidos)."""
    if huella and cuenta.huella_dispositivo != huella:
        CuentaCliente.objects.filter(pk=cuenta.pk, empresa=cuenta.empresa).update(huella_dispositivo=huella)
        cuenta.huella_dispositivo = huella


# ── Alta del referido ───────────────────────────────────────────────────────────────────────────────────────────

def _estado_antifraude(empresa, referidor, huella):
    """`(estado, motivo)` del nuevo referido según los límites del programa y la huella del referidor."""
    programa = ProgramaReferidos.de(empresa)
    desde = timezone.now() - timedelta(hours=24)
    recientes = Referido.objects.filter(empresa=empresa, referidor=referidor, creado_en__gte=desde).count()
    if recientes >= programa.referidos_por_dia:
        return 'en_revision', MOTIVO_LIMITE_DIA
    if huella and referidor.huella_dispositivo and hmac.compare_digest(huella, referidor.huella_dispositivo):
        return 'en_revision', MOTIVO_MISMA_HUELLA
    return 'valido', ''


def registrar_referido(empresa, referidor, cuenta, origen, huella=''):
    """Liga a `cuenta` con su referidor. Lanza `RegistroRechazado` (sin cambiar nada) si no procede.

    Un referido solo tiene un referidor y no se cambia; nadie se refiere a sí mismo; ambos son de la misma empresa.
    Aplica el antifraude: pasarse de referidos por día o compartir dispositivo con el referidor lo deja `en_revision`.
    """
    if referidor.empresa_id != empresa.pk or cuenta.empresa_id != empresa.pk:
        raise RegistroRechazado(MSG_OTRA_EMPRESA)
    if referidor.pk == cuenta.pk:
        raise RegistroRechazado(MSG_AUTO_REFERIDO)
    huella = huella or ''
    try:
        with transaction.atomic():
            # Se serializa por referidor: dos altas a la vez no se saltan el límite diario.
            referidor = CuentaCliente.objects.select_for_update().get(pk=referidor.pk, empresa=empresa)
            if Referido.objects.filter(referido=cuenta).exists():
                raise RegistroRechazado(MSG_YA_REFERIDO)
            estado, motivo = _estado_antifraude(empresa, referidor, huella)
            referido = Referido.objects.create(empresa=empresa, referidor=referidor, referido=cuenta, origen=origen,
                                               estado=estado, motivo=motivo, huella=huella)
            auditar(empresa, None, 'referido_registrado', referido, 'Referido registrado',
                    {'origen': origen, 'estado': estado, 'referidor': referidor.pk, 'referido': cuenta.pk})
    except IntegrityError:
        raise RegistroRechazado(MSG_YA_REFERIDO) from None
    return referido


def primer_nombre(cuenta):
    return (cuenta.nombre.split() or [''])[0]


def _rechazar_si_ya_es_cliente(empresa, referidor, cedula, email, telefono):
    """Quien ya tiene cuenta en la empresa no puede ser referido; usar los datos del referidor es auto-referido."""
    if (cedula == referidor.cedula or email == referidor.email.lower()
            or (telefono and telefono == normalizar_telefono(referidor.telefono))):
        # Mismo mensaje que "ya eres cliente": un enlace público no debe confirmar los datos del referidor.
        raise RegistroRechazado(MSG_YA_CLIENTE)
    filtro = Q(cedula=cedula) | Q(email__iexact=email)
    if telefono:
        filtro |= Q(telefono=telefono)
    if CuentaCliente.objects.filter(empresa=empresa).filter(filtro).exists():
        raise RegistroRechazado(MSG_YA_CLIENTE)


def registrar_por_invitacion(empresa, referidor, datos, huella='', ip=''):
    """Registro con invitación: crea la cuenta, la liga a su referidor y manda el código de verificación del correo.

    `datos` ya viene validado en su forma (nombre, cedula, email, telefono, password, acepta_promociones) y el cliente
    aceptó términos y privacidad. Comparte con el registro libre `clientes.registro`. Devuelve `(cuenta, envio)`,
    con `envio` 'enviado', 'fallo', etc. Lanza `RegistroRechazado` sin dejar nada guardado. Un fallo del correo
    NUNCA rompe el registro: la cuenta queda creada y el cliente pide otro código en «Mi cuenta».
    """
    cedula, email = normalizar_cedula(datos['cedula']), datos['email'].strip().lower()
    telefono = normalizar_telefono(datos['telefono'])
    _rechazar_si_ya_es_cliente(empresa, referidor, cedula, email, telefono)
    try:
        return registro_cuentas.crear_cuenta_de_registro(
            empresa, dict(datos, cedula=cedula, email=email, telefono=telefono), pendiente=False, huella=huella, ip=ip,
            al_crear=lambda cuenta: registrar_referido(empresa, referidor, cuenta, 'invitacion', huella))
    except registro_cuentas.CuentaYaExiste:  # otra persona tomó ese correo o cédula en el mismo instante
        raise RegistroRechazado(MSG_YA_CLIENTE) from None


def vincular_desde_caja(empresa, cuenta, texto, cuenta_nueva):
    """Alta en caja: liga a la cuenta recién creada con el código de quien la recomendó. Devuelve el `Referido`.

    Solo vincula cuentas NUEVAS de la persona: quien ya era cliente de la tienda no puede pasar a ser referido.
    """
    if not cuenta_nueva:
        raise RegistroRechazado(MSG_CUENTA_EXISTENTE_EN_CAJA)
    if programa_activo(empresa) is None:
        raise RegistroRechazado(MSG_PROGRAMA_INACTIVO)
    referidor = cuenta_por_codigo(empresa, texto)
    if referidor is None:
        raise RegistroRechazado(MSG_CODIGO_INVALIDO)
    return registrar_referido(empresa, referidor, cuenta, 'caja')


def panel_de_invitacion(request, empresa, cuenta):
    """Lo que ve el cliente en «Mi cuenta»: su enlace, el texto para WhatsApp y el QR. None si no hay programa activo.

    De paso guarda la huella del dispositivo desde el que comparte y evalúa sus premios pendientes (respaldo perezoso
    para los que esperan los días de liberación); un fallo de referidos nunca rompe «Mi cuenta».
    """
    if programa_activo(empresa) is None:
        return None
    try:
        recordar_dispositivo(cuenta, huella_de(request))
        enlace = request.build_absolute_uri(reverse('referido_enlace', args=[empresa.slug, codigo_de(cuenta)]))
        evaluar(cuenta)
    except Exception:
        registro.exception('No se pudo preparar la invitación de la cuenta %s', cuenta.pk)
        return None
    texto = f'¡Te invito a {empresa.nombre}! Regístrate con mi enlace: {enlace}'
    return {'enlace': enlace, 'whatsapp': f'https://wa.me/?text={quote(texto)}'}


# ── Eventos (ganchos) ───────────────────────────────────────────────────────────────────────────────────────────

def _evaluar_al_confirmar(empresa_id, referidor_id):
    cuenta = CuentaCliente.objects.filter(pk=referidor_id, empresa=empresa_id).select_related('empresa').first()
    if cuenta is not None:
        try:
            evaluar(cuenta)
        except Exception:  # un premio que falla se reintenta en la próxima evaluación; nunca rompe el evento
            registro.exception('No se pudo evaluar el programa de referidos de la cuenta %s', referidor_id)


def _seguro(funcion):
    """El evento que dispara un gancho nunca se rompe por un fallo de referidos (queda en el registro)."""
    def envuelta(*args, **kwargs):
        try:
            with transaction.atomic():  # punto de guardado: un error de base de datos no deja la transacción rota
                return funcion(*args, **kwargs)
        except Exception:
            registro.exception('Falló el gancho de referidos %s', funcion.__name__)
    envuelta.__name__ = funcion.__name__
    return envuelta


def _programar_evaluacion(referido):
    empresa_id, referidor_id = referido.empresa_id, referido.referidor_id
    transaction.on_commit(lambda: _evaluar_al_confirmar(empresa_id, referidor_id))


@_seguro
def al_verificar_correo(cuenta):
    """La cuenta verificó su correo: si es un referido, ese hecho cuenta (una sola vez)."""
    referido = Referido.objects.select_for_update().filter(empresa=cuenta.empresa_id, referido=cuenta).first()
    if referido is None or referido.verificado_en is not None:
        return
    referido.verificado_en = timezone.now()
    referido.save(update_fields=['verificado_en'])
    auditar(cuenta.empresa, None, 'referido_verificado', referido, 'El referido verificó su cuenta',
            {'estado': referido.estado})
    _programar_evaluacion(referido)


def cuenta_de_la_venta(venta):
    """La cuenta de la tienda de la MISMA empresa a la que pertenece la venta (por su cuenta o por la cédula)."""
    cuenta = venta.cuenta_cliente
    if cuenta is not None and cuenta.empresa_id == venta.empresa_id:
        return cuenta
    cedula = normalizar_cedula(venta.ruc_cliente or getattr(venta.cliente, 'ruc_cedula', ''))
    if not cedula:
        return None
    return CuentaCliente.objects.filter(empresa=venta.empresa_id, cedula=cedula).first()


@_seguro
def al_confirmar_venta(venta):
    """Una venta quedó confirmada (pedido aceptado o venta de mostrador): puede ser la primera compra del referido."""
    cuenta = cuenta_de_la_venta(venta)
    if cuenta is None:
        return
    referido = Referido.objects.select_for_update().filter(empresa=venta.empresa_id, referido=cuenta).first()
    if referido is None or referido.primera_compra_venta_id is not None:
        return  # una persona cuenta una sola vez por empresa
    referido.primera_compra_venta = venta
    referido.primera_compra_en = timezone.now()
    referido.save(update_fields=['primera_compra_venta', 'primera_compra_en'])
    auditar(venta.empresa, None, 'referido_primera_compra', referido, 'El referido hizo su primera compra',
            {'estado': referido.estado, 'venta': venta.pk})
    _programar_evaluacion(referido)


@_seguro
def al_anular_venta(venta):
    """La venta se anuló o el pedido se canceló: si era la primera compra de un referido, deja de contar."""
    liberados = Referido.objects.select_for_update().filter(empresa=venta.empresa_id, primera_compra_venta=venta)
    for referido in liberados:
        referido.primera_compra_venta = None
        referido.primera_compra_en = None
        referido.save(update_fields=['primera_compra_venta', 'primera_compra_en'])
        auditar(venta.empresa, None, 'referido_compra_anulada', referido, 'La primera compra del referido dejó de contar',
                {'venta': venta.pk})


# ── Emisión de premios ──────────────────────────────────────────────────────────────────────────────────────────

def _inicio_de_mes():
    return timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _contadores(programa, referidor):
    """Referidos válidos por evento: la verificación espera los días de liberación; la compra exige su venta."""
    validos = Referido.objects.filter(empresa=programa.empresa_id, referidor=referidor, estado='valido')
    limite = timezone.now() - timedelta(days=programa.dias_liberacion)
    return {'verificacion': validos.filter(verificado_en__isnull=False, verificado_en__lte=limite).count(),
            'primera_compra': validos.filter(primera_compra_venta__isnull=False).count()}


def _copia_de_reglas(programa, nivel, filas, ciclo, contados, precios=None):
    precios = precios or {}
    return {
        'programa': {'id': programa.pk, 'referidos_por_dia': programa.referidos_por_dia,
                     'premios_por_mes': programa.premios_por_mes, 'dias_liberacion': programa.dias_liberacion},
        'nivel': {'id': nivel.pk, 'orden': nivel.orden, 'nombre': nivel.nombre, 'evento': nivel.evento,
                  'cantidad': nivel.cantidad, 'tipo_premio': nivel.tipo_premio, 'valor': f'{nivel.valor:.2f}',
                  'vigencia_dias': nivel.vigencia_dias, 'repetible': nivel.repetible, 'limite_mes': nivel.limite_mes,
                  # `precio`: el de venta al ganar (R3: sirve para estimar el costo del premio canjeado).
                  'productos': [{'producto_id': f.producto_id, 'nombre': f.nombre, 'cantidad': f.cantidad,
                                 'precio': f'{precios[f.producto_id]:.2f}' if f.producto_id in precios else None}
                                for f in filas]},
        'ciclo': ciclo, 'referidos_contados': contados, 'emitido_en': timezone.now().isoformat(),
    }


def _productos_del_premio(empresa, filas):
    """Los productos que SIGUEN existiendo en el catálogo de la empresa, como (Producto, cantidad)."""
    por_id = {p.pk: p for p in Producto.objects.filter(empresa=empresa, pk__in=[f.producto_id for f in filas
                                                                                  if f.producto_id])}
    return [(por_id[f.producto_id], f.cantidad) for f in filas if f.producto_id in por_id]


def _avisar_pendiente(empresa, referidor, nivel, ciclo, motivo):
    descripcion = f'Premio pendiente: nivel {nivel.orden}, ciclo {ciclo}'
    if not RegistroAuditoria.objects.filter(empresa=empresa, accion='referido_premio_pendiente', modelo='cuentacliente',
                                            objeto_id=referidor.pk, descripcion=descripcion).exists():
        auditar(empresa, None, 'referido_premio_pendiente', referidor, descripcion, {'motivo': motivo[:150]})


def evaluar(referidor):
    """Emite los premios que `referidor` ya ganó y todavía no tiene. Devuelve la lista de cupones NUEVOS.

    Solo con el programa `activo`. Bloquea la cuenta del referidor mientras evalúa y cada cupón lleva un `origen_id`
    fijo (`referido:<cuenta>:<evento>:<cantidad>:<ciclo>`: la META es lo que identifica el logro, no el premio ni el
    orden), así que repetirlo no duplica y cambiar solo el premio de un nivel ya ganado no emite otro. Respeta el límite mensual de cada
    nivel y el tope mensual de la empresa: lo que no cabe ahora se emite en una evaluación posterior.
    """
    empresa = referidor.empresa
    programa = programa_activo(empresa)
    if programa is None:
        return []
    nuevos = []
    with transaction.atomic():
        referidor = CuentaCliente.objects.select_for_update().select_related('empresa').get(
            pk=referidor.pk, empresa=empresa)
        contados = _contadores(programa, referidor)
        inicio = _inicio_de_mes()
        del_mes = Cupon.objects.filter(empresa=empresa, origen='referido', creado_en__gte=inicio)
        emitidos_mes = del_mes.count()
        for nivel in programa.niveles.filter(activo=True).order_by('orden').prefetch_related('productos'):
            n = contados[nivel.evento]
            ciclos = n // nivel.cantidad if nivel.repetible else int(n >= nivel.cantidad)
            filas = list(nivel.productos.all())
            for ciclo in range(1, ciclos + 1):
                origen_id = f'referido:{referidor.pk}:{nivel.evento}:{nivel.cantidad}:{ciclo}'
                if _ya_emitido(empresa, origen_id):
                    continue
                if programa.premios_por_mes and emitidos_mes >= programa.premios_por_mes:
                    return nuevos  # tope de la empresa: el resto se emite en una evaluación posterior
                if nivel.limite_mes and del_mes.filter(
                        reglas__nivel__evento=nivel.evento,
                        reglas__nivel__cantidad=nivel.cantidad).count() >= nivel.limite_mes:
                    break  # tope de la meta este mes (aunque el dueño haya guardado las reglas otra vez)
                cupon = _emitir(empresa, programa, referidor, nivel, filas, ciclo, n, origen_id)
                if cupon is not None:
                    nuevos.append(cupon)
                    emitidos_mes += 1
    return nuevos


def _ya_emitido(empresa, origen_id):
    return Cupon.objects.filter(empresa=empresa, origen_id=origen_id).exists()


def _emitir(empresa, programa, referidor, nivel, filas, ciclo, contados, origen_id):
    productos = _productos_del_premio(empresa, filas) if nivel.tipo_premio == 'productos' else []
    premio = texto_premio(nivel.tipo_premio, nivel.valor, [(p.nombre, c) for p, c in productos])
    try:
        with transaction.atomic():
            cupon, creado = emitir(
                empresa, referidor, origen='referido', descripcion=f'{nivel.nombre}: {premio}'[:200],
                tipo=nivel.tipo_premio, valor=nivel.valor, productos=productos, dias=nivel.vigencia_dias,
                reglas=_copia_de_reglas(programa, nivel, filas, ciclo, contados, {p.pk: p.precio for p, _ in productos}),
                origen_id=origen_id)
            if creado:
                auditar(empresa, None, 'referido_premio', cupon, f'Premio de referidos emitido: nivel {nivel.orden}',
                        {'nivel': nivel.orden, 'ciclo': ciclo, 'tipo': nivel.tipo_premio, 'cuenta': referidor.pk})
                # R2a (S10): el correo sale una sola vez, al confirmar la transacción y solo con el cupón recién creado.
                avisos.programar_correo_de_premio(cupon)
    except CuponError as error:  # p. ej. el producto del premio ya no existe: queda pendiente y se avisa al dueño
        _avisar_pendiente(empresa, referidor, nivel, ciclo, str(error))
        return None
    return cupon if creado else None


# ── Revisión manual del dueño (R3, S8) ──────────────────────────────────────────────────────────────────────────

MSG_REFERIDO_NO_ENCONTRADO = 'No encontramos ese referido en esta tienda.'
MSG_YA_REVISADO = 'Este referido ya fue revisado.'
ACCIONES_REVISION = {'aprobar': ('valido', 'referido_aprobado', 'Referido aprobado por el dueño'),
                     'rechazar': ('rechazado', 'referido_rechazado', 'Referido rechazado por el dueño')}


class RevisionError(Exception):
    """La revisión no procede; el mensaje está en español y listo para mostrarse."""


def resolver_revision(empresa, referido_id, accion, usuario):
    """Aprueba o rechaza un referido `en_revision` de ESTA empresa. Devuelve el `Referido` ya actualizado.

    Aprobar lo hace contar y evalúa los premios del referidor; rechazar es definitivo y conserva la fila y su motivo
    (historial). Solo se resuelve lo que sigue en revisión: repetir la acción no cambia nada. Nunca se bloquea ni se
    desactiva a ningún cliente. La auditoría lleva ids y estados, nunca datos personales.
    """
    if accion not in ACCIONES_REVISION:
        raise RevisionError('Elige aprobar o rechazar.')
    estado, clave, descripcion = ACCIONES_REVISION[accion]
    with transaction.atomic():
        referido = Referido.objects.select_for_update().filter(pk=referido_id, empresa=empresa).first()
        if referido is None:
            raise RevisionError(MSG_REFERIDO_NO_ENCONTRADO)
        if referido.estado != 'en_revision':
            raise RevisionError(MSG_YA_REVISADO)
        referido.estado, referido.revisado_en, referido.revisado_por = estado, timezone.now(), usuario
        referido.save(update_fields=['estado', 'revisado_en', 'revisado_por'])
        auditar(empresa, usuario, clave, referido, descripcion,
                {'referidor': referido.referidor_id, 'referido': referido.referido_id, 'motivo': referido.motivo[:150]})
    if estado == 'valido':
        # Después del commit (aunque haya una transacción externa): un fallo de la evaluación no deshace la revisión.
        transaction.on_commit(lambda: _evaluar_al_confirmar(empresa.pk, referido.referidor_id))
    return referido


def referidos_en_revision(empresa):
    return Referido.objects.filter(empresa=empresa, estado='en_revision').select_related('referidor', 'referido')


def referidos_revisados(empresa, limite=20):
    """Los últimos resueltos por el dueño (aprobados o rechazados), como historial de la pantalla."""
    return (Referido.objects.filter(empresa=empresa, revisado_en__isnull=False).select_related('referidor', 'referido')
            .order_by('-revisado_en', '-id')[:limite])
