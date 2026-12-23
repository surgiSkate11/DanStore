"""Mega sistema F3: «vista del cliente» del superadmin. Solo lectura: nunca crea pedidos ni escribe nada.

Mecanismo (decidido leyendo settings y middleware):
- El directorio se dibuja en el servidor con las mismas funciones públicas de `directorio.py` (visibles,
  categorias, buscar, estado_horario) y los parciales del directorio, sin formularios. No se enmarca
  `/explorar/*`: sigue con `X-Frame-Options: DENY`; enmarcarlo no garantiza ver la vista previa con el
  directorio cerrado. Las tarjetas enlazan a esta vista.
- La tienda (`/tienda/<slug>/`, pública y ya SAMEORIGIN) va en un `<iframe sandbox>` SIN ningún permiso:
  sin `allow-forms` no se puede enviar ningún formulario (no hay `pedido_crear`), sin `allow-scripts` no
  corre JS (ni `fetch`) y sin `allow-same-origin` el marco queda en un origen opaco. Ojo: el navegador puede
  enviar igual la cookie de sesión al cargar el marco; la garantía de no escritura es el sandbox, no la sesión.
"""
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_deny
from django.views.decorators.http import require_GET

from empresas.models import Empresa
from empresas.modulos import tienda_abierta

from . import directorio
from .models import AjustesMega, CategoriaMega
from .views import solo_superadmin
from .views_directorio import _tarjeta


@solo_superadmin
@require_GET
@xframe_options_deny
def vista_cliente(request, empresa_id=None):
    contexto = {'directorio_publico': AjustesMega.directorio_publico()}
    if empresa_id is None:
        # Un `categoria` desconocido o inactivo se ignora (se muestran todos), igual que un número de página inválido.
        slug = request.GET.get('categoria') or ''
        categoria = (CategoriaMega.objects.filter(slug=slug, activa=True).first()
                     if slug.isascii() and slug.isprintable() else None)
        pagina = Paginator(directorio.buscar(categoria=categoria), directorio.POR_PAGINA).get_page(
            request.GET.get('pagina'))
        contexto.update(categorias=directorio.categorias(), categoria=categoria, pagina=pagina,
                        tarjetas=[_tarjeta(e) for e in pagina.object_list])
        return render(request, 'megasistema/vista_cliente.html', contexto)

    empresa = get_object_or_404(
        Empresa.objects.select_related('ficha_mega__categoria', 'ajustes_tienda'), pk=empresa_id)
    anotada = directorio.con_datos(directorio.visibles().select_related('ficha_mega__categoria')).filter(
        pk=empresa.pk).first()
    en_directorio = anotada is not None
    contexto.update(empresa=empresa, en_directorio=en_directorio, tienda_abierta=tienda_abierta(empresa))
    if en_directorio:
        contexto['tarjeta'] = _tarjeta(anotada)
    if contexto['tienda_abierta']:
        contexto['marco_tienda'] = reverse('tienda_publica', args=[empresa.slug])
    return render(request, 'megasistema/vista_cliente.html', contexto)
