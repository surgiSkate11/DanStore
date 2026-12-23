"""Pantalla del dueño «Programa de referidos» (R1a, S2, S3, S4, S12).

Todo está protegido con `requiere_modulo('referidos')`: sin el módulo en el plan, ni el dueño ni un empleado
entran. Un cajero con solo `ventas` no ve ni edita el programa. Los datos siempre salen de `request.empresa`;
las reglas viven en `referidos.configuracion` y los errores llegan como toasts de Django messages.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from empresas.mixins import requiere_modulo
from productos.models import Producto

from .configuracion import (ConfiguracionError, cambiar_estado, guardar_configuracion, niveles_desde_post,
                            parametros_desde_post)
from .models import EVENTOS, MAX_NIVELES, TIPOS_PREMIO, NivelProductoPremio, ProgramaReferidos
from . import panel as estadisticas_panel, premios
from .servicio import RevisionError, referidos_en_revision, referidos_revisados, resolver_revision

RESULTADOS_BUSQUEDA = 20
LIMITE_BUSQUEDAS_POR_MINUTO = '120/m'
MENSAJES_ESTADO = {
    'activar': 'Programa activado.',
    'pausar': 'Programa pausado. Los premios ya ganados no se pierden.',
    'terminar': 'Programa terminado. Los premios ya ganados no se pierden.',
}
NIVEL_VACIO = {'nombre': '', 'evento': 'verificacion', 'cantidad': 1, 'tipo_premio': 'productos', 'valor': '',
               'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': [], 'vista_previa': ''}


def _fila(producto, nombre, cantidad):
    """Fila de producto para la plantilla; `producto` es None si ya no existe (o no es de esta tienda)."""
    sin_stock = producto is not None and (producto.stock < _entero(cantidad, 1) or producto.estado != 'disponible')
    return {'id': producto.pk if producto else '', 'nombre': nombre, 'cantidad': cantidad,
            'eliminado': producto is None, 'sin_stock': sin_stock}


def _entero(valor, defecto):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto


def _niveles_guardados(programa):
    productos = Prefetch('productos', queryset=NivelProductoPremio.objects.select_related('producto'))
    niveles = []
    for nivel in programa.niveles.prefetch_related(productos):
        niveles.append({
            'nombre': nivel.nombre, 'evento': nivel.evento, 'cantidad': nivel.cantidad,
            'tipo_premio': nivel.tipo_premio, 'valor': nivel.valor if nivel.tipo_premio != 'productos' else '',
            'vigencia_dias': nivel.vigencia_dias, 'repetible': nivel.repetible, 'limite_mes': nivel.limite_mes,
            'productos': [_fila(p.producto, p.nombre, p.cantidad) for p in nivel.productos.all()],
            'vista_previa': nivel.vista_previa})
    return niveles


def _niveles_del_formulario(empresa, crudos):
    """Lo que el dueño escribió, para devolvérselo si algo falló (los productos se buscan SOLO en su tienda)."""
    ids = {_entero(p, None) for nivel in crudos for p, _ in nivel['productos']} - {None}
    por_id = {p.pk: p for p in Producto.objects.filter(empresa=empresa, pk__in=[i for i in ids if 0 < i < 10 ** 9])}
    niveles = []
    for nivel in crudos:
        filas = []
        for bruto, cantidad in nivel['productos']:
            producto = por_id.get(_entero(bruto, None))
            filas.append(_fila(producto, producto.nombre if producto else '', cantidad))
        niveles.append({**nivel, 'productos': filas, 'vista_previa': ''})
    return niveles


def _pagina(request, programa, niveles):
    return render(request, 'referidos/programa.html', {
        'empresa': request.empresa, 'programa': programa, 'niveles': niveles or [dict(NIVEL_VACIO)],
        'nivel_vacio': NIVEL_VACIO, 'eventos': EVENTOS, 'tipos_premio': TIPOS_PREMIO, 'max_niveles': MAX_NIVELES})


@login_required
@requiere_modulo('referidos', accion='ver')
@require_GET
def programa(request):
    premios.procesar_si_toca(request.empresa)  # respaldo perezoso mientras no haya cron (R3): una vez por hora
    programa = ProgramaReferidos.de(request.empresa)
    return _pagina(request, programa, _niveles_guardados(programa))


@login_required
@requiere_modulo('referidos', accion='editar')
@require_POST
def guardar_programa(request):
    empresa = request.empresa
    crudos = niveles_desde_post(request.POST)
    try:
        avisos = guardar_configuracion(empresa, crudos, parametros_desde_post(request.POST), request.user)
    except ConfiguracionError as error:
        for mensaje in error.errores:
            messages.error(request, mensaje)
        return _pagina(request, ProgramaReferidos.de(empresa), _niveles_del_formulario(empresa, crudos))
    for aviso in avisos:
        messages.warning(request, aviso)
    messages.success(request, 'Programa de referidos guardado.')
    return redirect('programa_referidos')


@login_required
@requiere_modulo('referidos', accion='editar')
@require_POST
def cambiar_estado_programa(request):
    accion = request.POST.get('accion', '')
    try:
        cambiar_estado(request.empresa, accion, request.user)
    except ConfiguracionError as error:
        for mensaje in error.errores:
            messages.error(request, mensaje)
    else:
        messages.success(request, MENSAJES_ESTADO[accion])
    return redirect('programa_referidos')


@login_required
@requiere_modulo('referidos', accion='editar')
@require_GET
@ratelimit(group='referidos.buscar', key='user', rate=LIMITE_BUSQUEDAS_POR_MINUTO, method='GET', block=True)
def buscar_productos(request):
    """Buscador de productos del selector del premio: solo el catálogo de la empresa del usuario."""
    # PostgreSQL rechaza el carácter NUL en un texto (SQLite no): se quita antes de buscar.
    texto = request.GET.get('q', '').replace('\x00', '').strip()[:80]
    productos = Producto.objects.filter(empresa=request.empresa)
    if texto:
        productos = productos.filter(nombre__icontains=texto)
    return JsonResponse({'resultados': [
        {'id': p.pk, 'nombre': p.nombre, 'stock': p.stock, 'precio': str(p.precio),
         'disponible': p.estado == 'disponible' and p.stock > 0}
        for p in productos.order_by('nombre', 'pk')[:RESULTADOS_BUSQUEDA]]})


@login_required
@requiere_modulo('referidos', accion='editar')
@require_GET
def revision(request):
    """Cola de referidos que el antifraude dejó `en_revision` (R3, S8): el dueño aprueba o rechaza cada uno."""
    return render(request, 'referidos/revision.html', {
        'empresa': request.empresa, 'pendientes': list(referidos_en_revision(request.empresa)),
        'revisados': list(referidos_revisados(request.empresa))})


@login_required
@requiere_modulo('referidos', accion='editar')
@require_POST
def resolver(request, referido_id):
    try:
        referido = resolver_revision(request.empresa, referido_id, request.POST.get('accion', ''), request.user)
    except RevisionError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, 'Referido aprobado: ya cuenta para los premios.' if referido.estado == 'valido'
                         else 'Referido rechazado. Queda en el historial.')
    return redirect('revision_referidos')


@login_required
@requiere_modulo('referidos', accion='ver')
@require_GET
def panel(request):
    """Resultados y costos del programa de la empresa (R3, S4): referidos, premios, costo estimado y ranking."""
    premios.procesar_si_toca(request.empresa)  # respaldo perezoso mientras no haya cron
    return render(request, 'referidos/panel.html', {
        'empresa': request.empresa, 'programa': ProgramaReferidos.de(request.empresa),
        'datos': estadisticas_panel.estadisticas(request.empresa)})
