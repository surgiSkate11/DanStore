"""Pantallas de monitoreo y alertas del mega sistema (F4). Solo superadmin y solo lectura; solo conteos y tiempos (D4)."""
from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from empresas.models import Empresa

from . import alertas as alertas_mega
from . import monitoreo as monitoreo_mega
from .views import POR_PAGINA, solo_superadmin

SOLO_LEER = require_http_methods(['GET', 'HEAD'])


@solo_superadmin
@SOLO_LEER
def monitoreo(request):
    """Total de todos los negocios y una fila por negocio (los números salen de consultas agregadas)."""
    dias = monitoreo_mega.dias_de(request.GET.get('dias'))
    resultado = monitoreo_mega.indicadores(dias)
    pagina = Paginator(Empresa.objects.order_by('nombre', 'id'), POR_PAGINA).get_page(request.GET.get('page'))
    filas = [{'empresa': empresa, 'indicadores': resultado.de(empresa.pk)} for empresa in pagina]
    return render(request, 'megasistema/monitoreo.html', {
        'dias': dias, 'dias_opciones': monitoreo_mega.OPCIONES_DE_VENTANA, 'desde': resultado.desde,
        'total': resultado.total, 'filas': filas, 'pagina': pagina,
    })


@solo_superadmin
@SOLO_LEER
def alertas(request):
    """Todas las alertas abiertas, agrupadas por negocio."""
    lista = alertas_mega.abiertas()
    return render(request, 'megasistema/alertas.html', {
        'alertas': lista, 'cantidad': len(lista), 'horas_reclamo': alertas_mega.HORAS_RECLAMO_SIN_ATENDER,
    })
