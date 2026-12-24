"""Pantallas del superadmin para el mega sistema (F1). Solo conteos y nombres de negocio: sin datos personales (D4).

El control de acceso es el mismo de las vistas `saas_*` de `dashboard/views.py`: `login_required` y
`es_superadmin`, y quien no lo es recibe `PermissionDenied` (403).
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from empresas.models import Empresa
from empresas.modulos import tienda_abierta
from tiendita_project.utils import sin_nul
from usuarios.utils import es_superadmin

from . import activacion, alertas, monitoreo
from .models import AjustesMega, CambioMega, CategoriaMega, FichaMega

POR_PAGINA = 25
POR_PAGINA_HISTORIAL = 50


def solo_superadmin(vista):
    @login_required
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if not es_superadmin(request.user):
            raise PermissionDenied("Acceso exclusivo para administradores globales.")
        return vista(request, *args, **kwargs)
    return envuelta


def _filtrar(params):
    """(queryset de Empresa anotado, filtros normalizados) según el buscador y los filtros de la lista."""
    empresas = activacion.con_faltantes(
        Empresa.objects.select_related('suscripcion__plan', 'ficha_mega__categoria')).order_by('nombre', 'id')
    q = sin_nul(params.get('q')).strip()
    estado = params.get('estado') or ''
    categoria = params.get('categoria') or ''
    faltantes = params.get('faltantes') or ''
    if q:
        empresas = empresas.filter(Q(nombre__icontains=q) | Q(slug__icontains=q))
    if estado == 'activo':
        empresas = empresas.filter(ficha_mega__activo=True)
    elif estado == 'inactivo':
        empresas = empresas.exclude(ficha_mega__activo=True)
    else:
        estado = ''
    if categoria == 'sin':
        empresas = empresas.filter(ficha_mega__categoria__isnull=True)
    elif categoria.isascii() and categoria.isdigit():
        empresas = empresas.filter(ficha_mega__categoria_id=int(categoria))
    else:
        categoria = ''
    if faltantes == '1':
        empresas = empresas.filter(Q(tiene_horario=False) | Q(tiene_productos=False) | Q(tiene_ubicacion=False))
    elif faltantes == '0':
        empresas = empresas.filter(tiene_horario=True, tiene_productos=True, tiene_ubicacion=True)
    else:
        faltantes = ''
    return empresas, {'q': q, 'estado': estado, 'categoria': categoria, 'faltantes': faltantes}


@solo_superadmin
def lista(request):
    empresas, filtros = _filtrar(request.GET)
    pagina = Paginator(empresas, POR_PAGINA).get_page(request.GET.get('page'))
    filas = []
    for empresa in pagina:
        ficha = getattr(empresa, 'ficha_mega', None)
        suscripcion = getattr(empresa, 'suscripcion', None)
        filas.append({
            'empresa': empresa,
            'activo': bool(ficha and ficha.activo),
            'categoria': ficha.categoria if ficha else None,
            'plan': suscripcion.plan.nombre if suscripcion and suscripcion.plan else '',
            'faltantes': activacion.lista_de_faltantes(
                empresa.tiene_horario, empresa.tiene_productos, empresa.tiene_ubicacion),
        })
    return render(request, 'megasistema/lista.html', {
        'filas': filas, 'pagina': pagina, 'filtros': filtros,
        'categorias': CategoriaMega.objects.all(),
        'directorio_publico': AjustesMega.directorio_publico(),
        'registro_abierto': AjustesMega.registro_comprador_abierto(),
    })


@solo_superadmin
def ficha(request, empresa_id):
    empresa = get_object_or_404(Empresa.objects.select_related('suscripcion__plan'), pk=empresa_id)
    ficha_mega = FichaMega.objects.filter(empresa=empresa).select_related('categoria').first()
    suscripcion = getattr(empresa, 'suscripcion', None)
    dias = monitoreo.dias_de(request.GET.get('dias'))
    return render(request, 'megasistema/ficha.html', {
        'indicadores': monitoreo.indicadores(dias, empresa_ids=[empresa.pk]).de(empresa.pk),
        'dias': dias, 'dias_opciones': monitoreo.OPCIONES_DE_VENTANA,
        'alertas': alertas.abiertas(Empresa.objects.filter(pk=empresa.pk)),
        'empresa': empresa,
        'ficha': ficha_mega,
        'activo': bool(ficha_mega and ficha_mega.activo),
        'faltantes': activacion.faltantes(empresa),
        'acceso_tienda': tienda_abierta(empresa),
        'plan': suscripcion.plan.nombre if suscripcion and suscripcion.plan else '',
        'categorias': CategoriaMega.objects.filter(activa=True),
        'cambios': CambioMega.objects.filter(empresa=empresa)[:POR_PAGINA_HISTORIAL],
    })


def _cambiar(request, empresa_id, activo):
    empresa = get_object_or_404(Empresa.objects.select_related('suscripcion__plan'), pk=empresa_id)
    resultado = activacion.cambiar(empresa, request.user, activo, request.POST.get('motivo'))
    (messages.success if resultado.ok else messages.error)(request, resultado.mensaje)
    return redirect('mega_ficha', empresa_id=empresa.pk)


@solo_superadmin
@require_POST
def activar(request, empresa_id):
    return _cambiar(request, empresa_id, True)


@solo_superadmin
@require_POST
def desactivar(request, empresa_id):
    return _cambiar(request, empresa_id, False)


@solo_superadmin
@require_POST
def directorio(request):
    """Abre o cierra el directorio al público (`AjustesMega.publico`) con motivo; queda en el historial global."""
    accion = request.POST.get('accion')
    if accion not in ('abrir', 'cerrar'):
        messages.error(request, 'Elige si quieres abrir o cerrar el directorio.')
        return redirect('mega_lista')
    resultado = activacion.cambiar_directorio(request.user, accion == 'abrir', request.POST.get('motivo'))
    (messages.success if resultado.ok else messages.error)(request, resultado.mensaje)
    return redirect('mega_lista')


@solo_superadmin
@require_POST
def registro_compradores(request):
    """Abre o cierra el registro global de compradores (`AjustesMega.registro_abierto`) con motivo y registro (F8)."""
    accion = request.POST.get('accion')
    if accion not in ('abrir', 'cerrar'):
        messages.error(request, 'Elige si quieres abrir o cerrar el registro de compradores.')
        return redirect('mega_lista')
    resultado = activacion.cambiar_registro(request.user, accion == 'abrir', request.POST.get('motivo'))
    (messages.success if resultado.ok else messages.error)(request, resultado.mensaje)
    return redirect('mega_lista')


@solo_superadmin
@require_POST
def guardar_categoria(request, empresa_id):
    """Asigna (o quita) la categoría de la ficha. No toca `activo` ni el historial."""
    empresa = get_object_or_404(Empresa, pk=empresa_id)
    valor = (request.POST.get('categoria') or '').strip()
    categoria = None
    if valor:
        categoria = CategoriaMega.objects.filter(pk=int(valor), activa=True).first() if valor.isascii() and valor.isdigit() else None
        if categoria is None:
            messages.error(request, 'Elige una categoría válida.')
            return redirect('mega_ficha', empresa_id=empresa.pk)
    try:
        with transaction.atomic():
            if categoria is not None:
                # get_or_create: si otro POST crea la ficha a la vez, se usa la ya creada en lugar de duplicarla.
                ficha_mega, _ = FichaMega.objects.get_or_create(empresa=empresa)
            else:
                ficha_mega = FichaMega.objects.filter(empresa=empresa).first()
            if ficha_mega is not None:
                ficha_mega.categoria = categoria
                ficha_mega.save(update_fields=['categoria', 'actualizado_en'])
    except IntegrityError:
        messages.error(request, 'No se pudo guardar la categoría porque otro cambio se hizo al mismo tiempo. Inténtalo de nuevo.')
        return redirect('mega_ficha', empresa_id=empresa.pk)
    messages.success(request, 'Categoría guardada.')
    return redirect('mega_ficha', empresa_id=empresa.pk)


@solo_superadmin
def historial(request):
    pagina = Paginator(CambioMega.objects.all(), POR_PAGINA_HISTORIAL).get_page(request.GET.get('page'))
    return render(request, 'megasistema/historial.html', {'pagina': pagina})
