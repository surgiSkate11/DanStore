"""Aviso de premio ganado (R2a, S10): correo sin imágenes con botón a «Mi cuenta» y aviso en la página, una sola vez.

- El correo sale cuando `referidos.servicio` EMITE un premio (`creado=True`), después de confirmar la transacción
  (`on_commit`): volver a evaluar o reprocesar (`procesar_premios`) nunca lo repite, y si la transacción se deshace no
  sale. Solo a cuentas activas con el correo verificado (como los recordatorios). Un fallo del correo no se reintenta
  (el aviso de la página cubre ese caso) y NUNCA rompe la emisión, el registro, la compra ni el canje.
- El aviso de la página vive en `Cupon.aviso_visto_en`: se muestra una vez en «Mi cuenta» y queda marcado.
- Nunca se escribe el token, el código ni el correo en los registros; el correo no lleva el QR ni los códigos.
"""
import logging

from django.db import transaction
from django.utils import timezone

from cupones.models import Cupon
from empresas.correos import enviar_transaccional

registro = logging.getLogger(__name__)

PLANTILLA_PREMIO = 'premio_ganado'
MAX_AVISOS = 5  # los demás esperan a la próxima visita


def programar_correo_de_premio(cupon):
    """Manda el correo del premio recién emitido cuando se confirme la transacción en curso."""
    empresa_id, cupon_id = cupon.empresa_id, cupon.pk
    transaction.on_commit(lambda: enviar_correo_de_premio(empresa_id, cupon_id))


def enviar_correo_de_premio(empresa_id, cupon_id):
    """Correo `premio_ganado` al dueño del cupón. Devuelve True solo si salió; nunca lanza."""
    try:
        cupon = Cupon.objects.select_related('cuenta', 'empresa').filter(pk=cupon_id, empresa=empresa_id).first()
        if cupon is None or cupon.estado != 'disponible':
            return False
        cuenta = cupon.cuenta
        if not cuenta.activa or not cuenta.email or cuenta.email_verificado_en is None:
            return False
        from .premios import FORMAS_CANJE, _url_de_la_cuenta  # en la función: premios importa el servicio
        from .servicio import primer_nombre
        return enviar_transaccional(PLANTILLA_PREMIO, cuenta.email, {
            'nombre': primer_nombre(cuenta), 'tienda': cupon.empresa.nombre, 'premio': cupon.descripcion,
            'formas_canje': FORMAS_CANJE, 'vence': timezone.localtime(cupon.vence_en).strftime('%d/%m/%Y'),
            'boton_url': _url_de_la_cuenta(cupon.empresa)})
    except Exception:
        registro.exception('No se pudo mandar el correo del premio %s', cupon_id)
        return False


def textos_de_aviso(empresa, cuenta):
    """Avisos «¡Ganaste un premio!» que esta cuenta todavía no vio; los marca vistos (se muestran una sola vez)."""
    ahora = timezone.now()
    with transaction.atomic():
        pendientes = list(Cupon.objects.select_for_update().filter(
            empresa=empresa, cuenta=cuenta, origen='referido', estado='disponible', vence_en__gt=ahora,
            aviso_visto_en__isnull=True).order_by('creado_en', 'id')[:MAX_AVISOS])
        if not pendientes:
            return []
        Cupon.objects.filter(pk__in=[c.pk for c in pendientes], empresa=empresa,
                             aviso_visto_en__isnull=True).update(aviso_visto_en=ahora)
    return [f'¡Ganaste un premio! {c.descripcion}. Lo encuentras en «Mis premios». '
            f'Vence el {timezone.localtime(c.vence_en).strftime("%d/%m/%Y")}.' for c in pendientes]
