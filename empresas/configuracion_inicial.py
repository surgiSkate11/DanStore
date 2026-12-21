"""Asistente de configuración (Sprint 2, 4.5): estado de los pasos para dejar lista una tienda nueva.

El estado se calcula siempre a partir de los datos reales de UNA empresa; no se guarda un "paso
actual". Así el dueño puede retomar cuando quiera y no hace falta migrar nada.
"""
from django.urls import reverse

from .modulos import modulos_del_plan

from productos.models import Producto

from .models import AjustesTienda


def _tienda_completa(empresa):
    # Mínimo para vender: nombre visible, dirección de la tienda pública (slug) y un teléfono o
    # WhatsApp con el que el cliente pueda escribir. Nombre y slug se piden al crear la empresa;
    # el teléfono nace vacío y es lo que realmente falta en una empresa nueva.
    return bool(
        (empresa.nombre or '').strip()
        and (empresa.slug or '').strip()
        and (empresa.telefono_whatsapp or '').strip()
    )


def _horario_completo(empresa):
    # Solo cuenta cuando el dueño GUARDA los horarios (AjustesTienda.horario_confirmado_en). Abrir la
    # pantalla crea los 7 días con el horario inicial (HorarioAtencion.semana) pero no confirma nada.
    # Se consulta sin crear la fila de ajustes: calcular el estado no escribe.
    return AjustesTienda.objects.filter(empresa=empresa, horario_confirmado_en__isnull=False).exists()


def _primer_producto_completo(empresa):
    return Producto.objects.filter(empresa=empresa).exists()


def estado_configuracion(empresa):
    """Estado de los 3 pasos de `empresa` (y solo de ella), en orden.

    Devuelve {'pasos': [...], 'completos': int, 'total': int (3 con todos los módulos), 'faltan_obligatorios': int,
    'obligatorios_completos': bool, 'porcentaje': int}. Cada paso es un dict con codigo, titulo,
    descripcion, obligatorio, completo y url.
    """
    pasos = [
        {
            'codigo': 'tienda',
            'titulo': 'Datos de tu tienda',
            'descripcion': 'Tu WhatsApp, tus redes y tu sitio web para que tus clientes te escriban.',
            'obligatorio': True,
            'completo': _tienda_completa(empresa),
            'url': reverse('datos_tienda'),
        },
        {
            'codigo': 'horario',
            'titulo': 'Horario de atención',
            'descripcion': 'Indica qué días y a qué horas atiendes. Puedes saltar este paso y hacerlo después.',
            'obligatorio': False,
            'completo': _horario_completo(empresa),
            'url': reverse('horarios_tienda'),
        },
        {
            'codigo': 'primer_producto',
            'titulo': 'Primer producto',
            'descripcion': 'Crea tu primer producto para empezar a vender. Puedes saltar este paso y hacerlo después.',
            'obligatorio': False,
            'completo': _primer_producto_completo(empresa),
            'url': reverse('crear_producto'),
        },
    ]
    # Tienda T1 (S2): la guía solo enlaza a módulos que el plan incluye.
    modulos = modulos_del_plan(empresa)
    de_la_tienda = {'tienda', 'horario'}
    pasos = [p for p in pasos
             if (p['codigo'] in de_la_tienda and 'tienda' in modulos)
             or (p['codigo'] == 'primer_producto' and 'productos' in modulos)]
    total = len(pasos) or 1
    completos = sum(1 for paso in pasos if paso['completo'])
    faltan = sum(1 for paso in pasos if paso['obligatorio'] and not paso['completo'])
    return {
        'pasos': pasos,
        'completos': completos,
        'total': len(pasos),
        'faltan_obligatorios': faltan,
        'obligatorios_completos': faltan == 0,
        'porcentaje': round(completos * 100 / total),
    }
