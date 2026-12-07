"""Aviso al dueño por WhatsApp cuando un pedido pasa a `pagado` (4.3.0).

Reglas:
- Se programa con `transaction.on_commit`: sale solo después de confirmar la transacción del dueño y
  nunca puede revertirla (S3).
- Directo con hasta 3 intentos, solo ante `ErrorTemporal` (S4). El fallo queda en `AvisoPedido`.
- Solo lleva lo necesario del pedido: productos, total y hora de entrega (LOPDP, S6). Nada del cliente.
- Usa siempre el canal de la empresa del pedido (RS-01) y el token nunca llega al registro (RS-03).
"""
import logging
import time
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .adaptadores.whatsapp import TIMEOUT_SEGUNDOS, ErrorTemporal, ErrorWhatsApp, obtener_adaptador
from .models import AvisoPedido, CanalWhatsApp

logger = logging.getLogger(__name__)

MAX_INTENTOS = 3
PAUSAS_SEGUNDOS = (1, 2)  # entre intento y intento: 3 s en total como máximo
# Tiempo máximo de todo el envío (intentos + pausas). Va dentro de la petición del dueño y gunicorn corta a 30 s.
PRESUPUESTO_SEGUNDOS = 15
MAX_LARGO_PRODUCTOS = 300  # la plantilla admite hasta 1024 caracteres por parámetro; aquí hay margen
QUITO = ZoneInfo('America/Guayaquil')
DIAS = ('lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom')


def _dormir(segundos):
    """Pausa entre reintentos. Va aparte para que las pruebas la reemplacen."""
    time.sleep(segundos)


def _reloj():
    """Reloj monotónico del presupuesto. Va aparte para que las pruebas lo reemplacen."""
    return time.monotonic()


def programar_aviso_pedido_pagado(venta):
    """Deja el aviso para después del commit de la transacción actual."""
    transaction.on_commit(lambda: avisar_pedido_pagado(venta), robust=True)


def _productos(venta):
    """'2 × Pan de yuca, 1 × Torta': agrupa las filas de detalle (una por unidad) por producto."""
    cantidades = {}
    for detalle in venta.detalles.select_related('producto').order_by('id'):
        nombre = ' '.join(str(detalle.producto.nombre).split())
        clave = detalle.producto_id
        previo = cantidades.get(clave, (nombre, 0))
        cantidades[clave] = (previo[0], previo[1] + 1)
    texto = ', '.join(f'{cantidad} × {nombre}' for nombre, cantidad in cantidades.values())
    if len(texto) > MAX_LARGO_PRODUCTOS:
        texto = texto[:MAX_LARGO_PRODUCTOS - 1].rstrip(' ,') + '…'
    return texto or 'sin productos'


def _hora_entrega(venta):
    """'sáb 05/12 15:30' en hora de Guayaquil, o 'sin hora'."""
    if not venta.fecha_hora_entrega:
        return 'sin hora'
    local = timezone.localtime(venta.fecha_hora_entrega, QUITO)
    return f'{DIAS[local.weekday()]} {local:%d/%m %H:%M}'


def parametros_del_aviso(venta):
    """Los tres datos de la plantilla, en orden: productos, total y hora de entrega."""
    return [_productos(venta), f'${venta.total:.2f}', _hora_entrega(venta)]


def _sin_token(texto, canal):
    token = getattr(canal, 'token', '') or ''
    return str(texto).replace(token, '***') if token else str(texto)


def _inesperado(venta, excepcion):
    """Error que no es de WhatsApp: se registra solo el tipo, porque su mensaje podría traer secretos."""
    nombre = type(excepcion).__name__
    logger.error('Aviso del pedido %s: error inesperado (%s).', venta.pk, nombre)
    return f'Error inesperado al enviar el aviso ({nombre}).'


def _enviar(venta):
    """Devuelve (estado, intentos, id_mensaje, error). Cualquier fallo es 'fallido', nunca una excepción."""
    intentos = 0
    try:
        canal = CanalWhatsApp.de_empresa(venta.empresa)
        if canal is None:
            return 'fallido', 0, '', 'Sin canal de WhatsApp activo para este negocio.'
        adaptador = obtener_adaptador()
        parametros = parametros_del_aviso(venta)
        inicio = _reloj()
        while True:
            intentos += 1
            try:
                id_mensaje = adaptador.enviar_plantilla(
                    canal, canal.numero_dueno, settings.WHATSAPP_PLANTILLA_AVISO_PEDIDO,
                    settings.WHATSAPP_PLANTILLA_IDIOMA, parametros,
                )
                return 'enviado', intentos, id_mensaje, ''
            except ErrorTemporal as error:
                pausa = PAUSAS_SEGUNDOS[min(intentos, len(PAUSAS_SEGUNDOS)) - 1]
                # Otro intento solo si, en el peor caso (la pausa y un intento que agota su tiempo límite),
                # el envío completo sigue dentro del presupuesto.
                fuera_de_presupuesto = _reloj() - inicio + pausa + TIMEOUT_SEGUNDOS > PRESUPUESTO_SEGUNDOS
                if intentos >= MAX_INTENTOS or fuera_de_presupuesto:
                    return 'fallido', intentos, '', (
                        f'No se pudo enviar tras {intentos} '
                        f'{"intento" if intentos == 1 else "intentos"}: {_sin_token(error, canal)}'
                    )
                _dormir(pausa)
            except ErrorWhatsApp as error:
                return 'fallido', intentos, '', _sin_token(error, canal)
    except Exception as excepcion:  # noqa: BLE001: el aviso nunca debe romper la confirmación
        return 'fallido', intentos, '', _inesperado(venta, excepcion)


def avisar_pedido_pagado(venta):
    """Avisa al dueño del pedido pagado y registra el resultado. Nunca lanza: no debe tocar la confirmación."""
    try:
        estado, intentos, id_mensaje, error = _enviar(venta)
        if estado == 'fallido':
            logger.warning('Aviso del pedido %s (empresa %s) fallido: %s', venta.pk, venta.empresa_id, error)
        AvisoPedido.objects.create(
            empresa_id=venta.empresa_id, venta=venta, estado=estado, intentos=intentos,
            id_mensaje=id_mensaje, error=error,
        )
    except Exception as excepcion:  # noqa: BLE001
        logger.error('Aviso del pedido %s: no se pudo registrar (%s).', venta.pk, type(excepcion).__name__)
