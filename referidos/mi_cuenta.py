"""Lo de referidos que ve el cliente en «Mi cuenta» (R2a, S9, S10): «Mis referidos», «Mis premios» y el aviso de premio.

Siempre con la cuenta que ingresó en ESTA tienda: ni el progreso ni los premios de otro cliente o de otra empresa
llegan aquí. Sin el módulo `referidos` en el plan no hay nada. Con el programa pausado o terminado no hay enlace ni
progreso, pero los premios ya ganados siguen a la vista (S3: no se afectan). Un fallo de referidos nunca rompe «Mi
cuenta»: se registra y la página sale sin esta parte.
"""
import logging

from cupones.models import Cupon
from empresas.modulos import empresa_tiene_modulo

from . import avisos, servicio
from .ficha import niveles_de_cuenta
from .models import Referido

registro = logging.getLogger(__name__)

MAX_PREMIOS = 50


def _premios(empresa, cuenta):
    """Los premios de referidos de la cuenta: primero los disponibles, luego los demás, del más nuevo al más viejo."""
    premios = list(Cupon.objects.filter(empresa=empresa, cuenta=cuenta, origen='referido')
                   .order_by('-creado_en', '-id')[:MAX_PREMIOS])
    for premio in premios:
        premio.es_disponible = premio.estado_efectivo == 'disponible'
    return sorted(premios, key=lambda p: not p.es_disponible)  # estable: conserva el orden por fecha


def datos_de_mi_cuenta(request, empresa, cuenta):
    """`{'invitacion', 'niveles', 'en_revision', 'premios', 'mostrar_referidos', 'mostrar_premios', 'avisos'}` o `{}`."""
    if cuenta is None or cuenta.empresa_id != empresa.pk or not empresa_tiene_modulo(empresa, 'referidos'):
        return {}
    try:
        programa = servicio.programa_activo(empresa)
        datos = {'invitacion': None, 'niveles': [], 'en_revision': 0, 'mostrar_referidos': programa is not None}
        if programa is not None:
            # Primero la invitación: de paso evalúa los premios pendientes, que así salen ya en «Mis premios».
            datos['invitacion'] = servicio.panel_de_invitacion(request, empresa, cuenta)
            datos['niveles'] = niveles_de_cuenta(empresa, cuenta, programa)
            datos['en_revision'] = Referido.objects.filter(empresa=empresa, referidor=cuenta,
                                                          estado='en_revision').count()
        datos['premios'] = _premios(empresa, cuenta)
        datos['mostrar_premios'] = bool(datos['premios']) or programa is not None
        datos['avisos'] = avisos.textos_de_aviso(empresa, cuenta)
        return datos
    except Exception:
        registro.exception('No se pudo preparar «Mis referidos» de la cuenta %s', cuenta.pk)
        return {}
