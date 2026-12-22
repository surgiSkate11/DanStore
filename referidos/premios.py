"""Proceso periódico de premios (R3, S8, S10): liberar verificaciones, recordar y vencer.

`procesar_empresa` es idempotente: se puede correr cada hora desde el comando `procesar_premios` (cron) o, mientras
no haya cron, como respaldo perezoso al abrir el panel de referidos (`procesar_si_toca`, una vez por hora y empresa).
- Liberación: `evaluar` emite lo que ya cumplió los `dias_liberacion` (los eventos de compra y los topes del mes que
  esperaban también se emiten aquí).
- Recordatorios: como máximo `MAX_RECORDATORIOS` por premio disponible, solo a cuentas activas con el correo verificado.
  El primero sale cuando queda la mitad de la vigencia y el segundo cuando queda una quinta parte, con 12 horas de
  espera entre ambos. Cada corrida manda a lo sumo uno por premio. Un fallo del correo no gasta el recordatorio.
- Vencimientos: los cupones disponibles cuya fecha pasó se marcan `vencido`.
Nunca se escribe un token, un código ni un correo en la auditoría ni en los registros.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from clientes.models import CuentaCliente
from cupones.models import Cupon
from cupones.servicio import marcar_vencidos
from empresas.correos import enviar_transaccional
from empresas.modulos import empresa_tiene_modulo
from ventas.auditoria import auditar

from . import servicio
from .models import Referido

registro = logging.getLogger(__name__)

MAX_RECORDATORIOS = 2
FRACCION_RESTANTE = (0.5, 0.2)  # cuánto de la vigencia debe quedar para mandar el recordatorio 1.º y 2.º
ESPERA_ENTRE_RECORDATORIOS = timedelta(hours=12)
PLANTILLA_RECORDATORIO = 'recordatorio_premio'
FORMAS_CANJE = 'en tu próxima compra en línea o mostrando el QR en el local'
INTERVALO_PEREZOSO = 3600  # segundos


def _paso(nombre, empresa, funcion, *args):
    """Un paso que falla se registra y deja en 0: los demás pasos y las demás empresas siguen."""
    try:
        return funcion(*args)
    except Exception:
        registro.exception('Falló el paso «%s» de procesar premios en la empresa %s', nombre, empresa.pk)
        return 0


def liberar_verificaciones(empresa, ahora):
    """Evalúa a los referidores que ya tienen referidos válidos liberados. Devuelve cuántos premios se emitieron."""
    programa = servicio.programa_activo(empresa)
    if programa is None:
        return 0
    limite = ahora - timedelta(days=programa.dias_liberacion)
    liberados = Referido.objects.filter(empresa=empresa, referidor=OuterRef('pk'), estado='valido').filter(
        Q(verificado_en__lte=limite) | Q(primera_compra_venta__isnull=False))
    candidatos = (CuentaCliente.objects.filter(empresa=empresa, activa=True).filter(Exists(liberados))
                  .select_related('empresa'))
    emitidos = 0
    for cuenta in candidatos:
        try:
            emitidos += len(servicio.evaluar(cuenta))
        except Exception:  # un premio que falla se reintenta en la próxima corrida
            registro.exception('No se pudo evaluar el programa de referidos de la cuenta %s', cuenta.pk)
    return emitidos


def _toca_recordar(cupon, ahora):
    restante = (cupon.vence_en - ahora).total_seconds()
    total = (cupon.vence_en - cupon.creado_en).total_seconds()
    if restante > total * FRACCION_RESTANTE[cupon.recordatorios_enviados]:
        return False
    return (cupon.ultimo_recordatorio_en is None
            or ahora - cupon.ultimo_recordatorio_en >= ESPERA_ENTRE_RECORDATORIOS)


def _url_de_la_cuenta(empresa):
    """Enlace a «Mi cuenta» de la tienda. Sin una dirección pública conocida no hay botón (el correo igual sale)."""
    base = next((o for o in settings.CSRF_TRUSTED_ORIGINS if o.startswith('https://') and '*' not in o), '')
    return base.rstrip('/') + reverse('tienda_mi_cuenta', args=[empresa.slug]) if base else ''


def enviar_recordatorios(empresa, ahora):
    """Manda los recordatorios que tocan. Devuelve cuántos salieron."""
    if not empresa_tiene_modulo(empresa, 'referidos'):
        return 0
    candidatos = (Cupon.objects.filter(
        empresa=empresa, origen='referido', estado='disponible', vence_en__gt=ahora,
        recordatorios_enviados__lt=MAX_RECORDATORIOS, cuenta__activa=True, cuenta__email_verificado_en__isnull=False)
        .exclude(cuenta__email='').select_related('cuenta').order_by('pk'))
    enviados = 0
    for cupon in candidatos:
        if not _toca_recordar(cupon, ahora):
            continue
        numero, previo = cupon.recordatorios_enviados, cupon.ultimo_recordatorio_en
        # Se reserva el recordatorio ANTES de mandarlo: dos corridas a la vez no mandan dos veces.
        reservado = Cupon.objects.filter(pk=cupon.pk, empresa=empresa, estado='disponible',
                                         recordatorios_enviados=numero).update(
            recordatorios_enviados=numero + 1, ultimo_recordatorio_en=ahora)
        if not reservado:
            continue
        try:
            salio = enviar_transaccional(PLANTILLA_RECORDATORIO, cupon.cuenta.email, {
                'nombre': servicio.primer_nombre(cupon.cuenta), 'tienda': empresa.nombre, 'premio': cupon.descripcion,
                'formas_canje': FORMAS_CANJE, 'vence': timezone.localtime(cupon.vence_en).strftime('%d/%m/%Y'),
                'boton_url': _url_de_la_cuenta(empresa)})
        except Exception:
            registro.exception('No se pudo mandar el recordatorio del cupón %s', cupon.pk)
            salio = False
        if not salio:  # no gasta el recordatorio: se reintenta en la próxima corrida
            Cupon.objects.filter(pk=cupon.pk, empresa=empresa, recordatorios_enviados=numero + 1).update(
                recordatorios_enviados=numero, ultimo_recordatorio_en=previo)
            continue
        auditar(empresa, None, 'premio_recordatorio', cupon, 'Recordatorio de premio enviado', {'numero': numero + 1})
        enviados += 1
    return enviados


def procesar_empresa(empresa, ahora=None):
    """Corre los tres pasos para ESTA empresa. Devuelve `{'vencidos': n, 'liberados': n, 'recordatorios': n}`."""
    ahora = ahora or timezone.now()
    vencidos = _paso('vencimientos', empresa, marcar_vencidos, empresa, ahora)  # primero: no se recuerda lo vencido
    return {'vencidos': vencidos,
            'liberados': _paso('liberación', empresa, liberar_verificaciones, empresa, ahora),
            'recordatorios': _paso('recordatorios', empresa, enviar_recordatorios, empresa, ahora)}


def procesar_si_toca(empresa):
    """Respaldo perezoso: procesa la empresa a lo sumo una vez por hora. Nunca lanza (no rompe la pantalla)."""
    try:
        if not cache.add(f'referidos:procesar:{empresa.pk}', 1, INTERVALO_PEREZOSO):
            return None
        return procesar_empresa(empresa)
    except Exception:
        registro.exception('Falló el respaldo perezoso de procesar premios en la empresa %s', empresa.pk)
        return None
