"""Directorio público del mega sistema (F2). Con el directorio cerrado solo lo ve el superadmin (vista previa).

Todo es de solo lectura y solo muestra datos públicos del negocio. Cualquier otro caso responde 404.
"""
from functools import wraps
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, render

from usuarios.utils import es_superadmin

from . import directorio, insignias, ubicacion, visitas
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


def _tarjeta(empresa):
    """Datos públicos de un negocio para el listado y la ficha. `empresa` viene anotada con `directorio.con_datos()`."""
    ficha = empresa.ficha_mega
    categoria = ficha.categoria if ficha.categoria and ficha.categoria.activa else None
    cantidad = empresa.resenas_cantidad
    return {
        'empresa': empresa,
        # F5: ubicación del LOCAL (dato público del negocio), con punto decimal, para ordenar en el navegador.
        'lat': ubicacion.como_texto(ficha.latitud) if ficha.tiene_ubicacion else '',
        'lng': ubicacion.como_texto(ficha.longitud) if ficha.tiene_ubicacion else '',
        'descripcion': ficha.descripcion_corta,
        'categoria': categoria,
        'estado_horario': directorio.estado_anotado(empresa),
        # Mismo resultado que `resenas.servicio.resumen` (una prueba de paridad lo comprueba), sin una consulta por negocio.
        'resumen': {'promedio': float(empresa.resenas_promedio) if cantidad else None, 'cantidad': cantidad},
        'insignias': insignias.de(empresa),
    }


def _filtros(request):
    """Buscador y «abierto ahora» de la petición: (texto, abierto, consulta para los enlaces de paginación)."""
    texto = directorio.limpiar_busqueda(request.GET.get('q'))
    abierto = request.GET.get('abierto') == '1'
    parametros = ([('q', texto)] if texto else []) + ([('abierto', '1')] if abierto else [])
    return texto, abierto, urlencode(parametros)


def _pagina(request, negocios):
    pagina = Paginator(negocios, directorio.POR_PAGINA).get_page(request.GET.get('pagina'))
    return pagina, [_tarjeta(e) for e in pagina.object_list]


def _contexto(request, **extra):
    return {'vista_previa': request.vista_previa, **extra}


@directorio_abierto
def inicio(request):
    texto, abierto, consulta = _filtros(request)
    pagina, tarjetas = _pagina(request, directorio.buscar(texto, abierto_ahora=abierto))
    return render(request, 'megasistema/directorio/inicio.html', _contexto(
        request, q=texto, abierto=abierto, consulta=consulta, categorias=directorio.categorias(),
        pagina=pagina, tarjetas=tarjetas))


@directorio_abierto
def categoria(request, slug):
    cat = get_object_or_404(CategoriaMega, slug=slug, activa=True)
    texto, abierto, consulta = _filtros(request)
    pagina, tarjetas = _pagina(request, directorio.buscar(texto, categoria=cat, abierto_ahora=abierto))
    return render(request, 'megasistema/directorio/categoria.html', _contexto(
        request, q=texto, abierto=abierto, consulta=consulta, categoria=cat, pagina=pagina, tarjetas=tarjetas))


@directorio_abierto
def negocio(request, slug):
    empresa = get_object_or_404(
        directorio.con_datos(directorio.visibles().select_related('ficha_mega__categoria')), slug=slug)
    visitas.registrar(request, empresa)  # F4: una escritura por sesión, día y negocio; sin IP
    tarjeta = _tarjeta(empresa)
    return render(request, 'megasistema/directorio/negocio.html', _contexto(
        request, tarjeta=tarjeta, empresa=empresa, estado_horario=tarjeta['estado_horario'],
        resumen=tarjeta['resumen']))
