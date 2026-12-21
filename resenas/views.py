"""Moderación de reseñas por el dueño (P3, S1): ver las de SU empresa y ocultarlas o mostrarlas.

Vive dentro del módulo Tienda online: el mismo permiso que el resto de sus pantallas (`tienda` + `editar`).
La empresa sale de la petición, nunca del POST ni de la URL.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from empresas.mixins import requiere_modulo
from ventas.auditoria import auditar

from .models import Resena
from .servicio import resumen

POR_PAGINA = 20
MENSAJE_OCULTADA = 'Reseña ocultada: ya no se muestra en la tienda.'
MENSAJE_MOSTRADA = 'Reseña publicada de nuevo en la tienda.'


@login_required
@requiere_modulo('tienda', accion='editar')
def lista_resenas(request):
    empresa = request.empresa
    resenas = Resena.objects.filter(empresa=empresa).select_related('cuenta', 'venta')
    pagina = Paginator(resenas, POR_PAGINA).get_page(request.GET.get('pagina'))
    return render(request, 'resenas/lista_resenas.html', {
        'empresa': empresa, 'pagina': pagina, 'resumen': resumen(empresa),
        'ocultas': Resena.objects.filter(empresa=empresa, visible=False).count(),
    })


@login_required
@requiere_modulo('tienda', accion='editar')
@require_POST
def resena_alternar(request, pk):
    """Oculta una reseña visible o muestra una oculta. La de otra empresa responde 404 como si no existiera."""
    with transaction.atomic():
        resena = get_object_or_404(Resena.objects.select_for_update(), pk=pk, empresa=request.empresa)
        resena.visible = not resena.visible
        resena.save(update_fields=['visible', 'actualizada'])
        auditar(request.empresa, request.user, 'resena_mostrada' if resena.visible else 'resena_ocultada', resena,
                f'Reseña del pedido {resena.venta.numero_factura} '
                f'{"mostrada" if resena.visible else "ocultada"} en la tienda',
                {'estrellas': resena.estrellas, 'visible': resena.visible})
    messages.success(request, MENSAJE_MOSTRADA if resena.visible else MENSAJE_OCULTADA)
    return redirect('lista_resenas')
