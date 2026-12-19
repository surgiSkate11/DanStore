"""Factura por correo (tienda T5, S7): se envía al confirmar un pedido y se puede reenviar.

El correo lleva la factura en HTML (la misma plantilla que se imprime), sin generar PDF: es inmediato y
no depende de WeasyPrint. Un fallo del correo nunca deshace la confirmación: queda registrado y el
negocio puede reenviarla.
"""
import logging

from django.template.loader import render_to_string

from empresas.mail_utils import enviar_correo_saas
from django.utils import timezone

from .models import ConfiguracionFactura, Venta

logger = logging.getLogger(__name__)


def correo_del_cliente(venta):
    """Correo de la cuenta del cliente en ESTA tienda, o '' si la venta no tiene cuenta.

    Nunca se usa `venta.cliente.email`: los clientes se comparten entre empresas por la cédula, así que ese
    correo puede ser un dato que cargó otra empresa (aislamiento entre empresas, revisión GGA).
    """
    cuenta = venta.cuenta_cliente if venta.cuenta_cliente_id else None
    if cuenta is not None and cuenta.empresa_id == venta.empresa_id and cuenta.email:
        return cuenta.email
    return ''


def enviar_factura(venta):
    """Envía la factura de `venta` a su cliente. Devuelve el correo de destino, o '' si no se envió."""
    try:
        destino = correo_del_cliente(venta)
        if not destino:
            return ''
        config = ConfiguracionFactura.obtener_configuracion(venta.empresa_id)
        html = render_to_string('ventas/factura_pdf.html', {'venta': venta, 'config': config})
        texto = (f'Gracias por tu compra en {venta.empresa.nombre}.\n'
                 f'Factura {venta.numero_factura} por un total de ${venta.total}.\n')
        # Mismo SMTP que el resto del sistema (ConfiguracionSaaS), con su límite diario y reintentos.
        enviado = enviar_correo_saas(f'Tu factura {venta.numero_factura} de {venta.empresa.nombre}', texto,
                                     [destino], html_message=html)
        if not enviado:
            raise OSError('el servidor de correo no aceptó el mensaje')
    except Exception:  # noqa: BLE001 - plantilla, SMTP, red: corre después del commit y nunca debe dar 500
        logger.exception('No se pudo enviar la factura %s (empresa %s).', venta.numero_factura, venta.empresa_id)
        return ''
    Venta.objects.filter(pk=venta.pk).update(factura_enviada_a=destino, factura_enviada_en=timezone.now())
    return destino


def enviar_factura_por_id(venta_id):
    venta = Venta.objects.select_related('empresa', 'cliente', 'cuenta_cliente').filter(pk=venta_id).first()
    return enviar_factura(venta) if venta else ''
