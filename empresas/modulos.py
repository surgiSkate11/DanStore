"""Módulos que incluye el plan de una empresa: la única regla de acceso por plan (Lote 3a, S1-S5).

La usan el decorador `requiere_modulo`, el menú (`usuarios.context_processors.vocabulario`) y la
tienda pública, para que backend y menú nunca se contradigan.
"""
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect

# Módulo que habilita la tienda pública y los pedidos en línea.
MODULO_TIENDA = 'tienda'

# Códigos que protegen las vistas con `requiere_modulo` (deben existir como ModuloSaaS en un plan).
CODIGOS_MODULOS = ('ventas', 'productos', 'catalogos', 'clientes', 'sorteos', 'tienda', 'reportes', 'referidos')


def modulos_del_plan(empresa):
    """Códigos de los módulos del plan de la suscripción de `empresa` (conjunto vacío si no hay)."""
    if empresa is None:
        return set()
    suscripcion = getattr(empresa, 'suscripcion', None)
    plan = getattr(suscripcion, 'plan', None) if suscripcion else None
    if plan is None:
        return set()
    return {codigo.lower() for codigo in plan.modulos.values_list('codigo', flat=True)}


def empresa_tiene_modulo(empresa, codigo):
    return (codigo or '').lower() in modulos_del_plan(empresa)


def tienda_abierta(empresa):
    """La tienda pública recibe pedidos: empresa con acceso y con el módulo `tienda` en su plan (S4)."""
    return bool(empresa and empresa.acceso_activo and empresa_tiene_modulo(empresa, MODULO_TIENDA))


def mensaje_modulo_no_incluido(codigo):
    return (f"Tu plan no incluye el módulo «{codigo}». "
            "Para usarlo, cambia a un plan que lo incluya o escribe a soporte.")


def es_peticion_ajax(request):
    return (request.headers.get('x-requested-with') == 'XMLHttpRequest'
            or 'application/json' in request.headers.get('accept', ''))


def respuesta_modulo_no_incluido(request, codigo):
    """Aviso claro, nunca un 500: JSON 403 para AJAX y, para el resto, un toast y vuelta al panel."""
    mensaje = mensaje_modulo_no_incluido(codigo)
    if es_peticion_ajax(request):
        return JsonResponse({'success': False, 'error': mensaje}, status=403)
    messages.warning(request, mensaje, fail_silently=True)
    return redirect('dashboard_router')
