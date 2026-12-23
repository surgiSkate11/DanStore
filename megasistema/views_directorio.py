"""Directorio público del mega sistema (F2). Con el directorio cerrado solo lo ve el superadmin (vista previa).

Todo es de solo lectura y solo muestra datos públicos del negocio. Cualquier otro caso responde 404.
"""
from functools import wraps

from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from resenas import servicio as resenas
from usuarios.utils import es_superadmin

from . import directorio, ubicacion, visitas
from .models import AjustesMega, CategoriaMega


def directorio_abierto(vista):
    """404 salvo que el directorio esté abierto; el superadmin pasa siempre y ve el aviso de vista previa."""
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if AjustesMega.directorio_publico():
            request.vista_previa = False
        elif es_superadmin(request.user):
            request.vista_previa = True
        else:
            raise Http404('Página no encontrada')
        return vista(request, *args, **kwargs)
    return envuelta


def _tarjeta(empresa, ahora):
    """Datos públicos de un negocio para el listado y la ficha."""
    ficha = empresa.ficha_mega
    categoria = ficha.categoria if ficha.categoria and ficha.categoria.activa else None
    return {
        'empresa': empresa,
        # F5: ubicación del LOCAL (dato público del negocio), con punto decimal, para ordenar en el navegador.
        'lat': ubicacion.como_texto(ficha.latitud) if ficha.tiene_ubicacion else '',
        'lng': ubicacion.como_texto(ficha.longitud) if ficha.tiene_ubicacion else '',
        'descripcion': ficha.descripcion_corta,
        'categoria': categoria,
        'estado_horario': directorio.estado_horario(empresa, ahora),
        'resumen': resenas.resumen(empresa),
    }


def _pagina(request, negocios):
    pagina = Paginator(negocios, directorio.POR_PAGINA).get_page(request.GET.get('pagina'))
    ahora = timezone.now()
    return pagina, [_tarjeta(e, ahora) for e in pagina.object_list]


def _contexto(request, **extra):
    return {'vista_previa': request.vista_previa, **extra}


@directorio_abierto
def inicio(request):
    texto = directorio.limpiar_busqueda(request.GET.get('q'))
    pagina, tarjetas = _pagina(request, directorio.buscar(texto))
    return render(request, 'megasistema/directorio/inicio.html', _contexto(
        request, q=texto, categorias=directorio.categorias(), pagina=pagina, tarjetas=tarjetas))


@directorio_abierto
def categoria(request, slug):
    cat = get_object_or_404(CategoriaMega, slug=slug, activa=True)
    texto = directorio.limpiar_busqueda(request.GET.get('q'))
    pagina, tarjetas = _pagina(request, directorio.buscar(texto, categoria=cat))
    return render(request, 'megasistema/directorio/categoria.html', _contexto(
        request, q=texto, categoria=cat, pagina=pagina, tarjetas=tarjetas))


@directorio_abierto
def negocio(request, slug):
    empresa = get_object_or_404(
        directorio.visibles().select_related('ficha_mega__categoria', 'ajustes_tienda'), slug=slug)
    visitas.registrar(request, empresa)  # F4: una escritura por sesión, día y negocio; sin IP
    tarjeta = _tarjeta(empresa, None)
    return render(request, 'megasistema/directorio/negocio.html', _contexto(
        request, tarjeta=tarjeta, empresa=empresa, estado_horario=tarjeta['estado_horario'],
        resumen=tarjeta['resumen']))
