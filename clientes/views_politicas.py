"""Política de privacidad y términos de cada tienda (Tienda T4c, S4, LOPDP). Páginas públicas, solo de lectura.

La empresa sale del slug; el texto nombra al negocio como responsable. Solo existen si la tienda está abierta.
"""
from django.shortcuts import render

from . import consentimientos
from .views_tienda import _tienda


def _pagina(request, slug, plantilla):
    empresa = _tienda(slug)
    return render(request, plantilla, {'empresa': empresa, 'version': consentimientos.VERSION_TEXTOS})


def tienda_privacidad(request, slug):
    return _pagina(request, slug, 'tienda/privacidad.html')


def tienda_terminos(request, slug):
    return _pagina(request, slug, 'tienda/terminos.html')
