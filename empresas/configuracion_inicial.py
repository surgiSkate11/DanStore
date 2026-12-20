"""Asistente de configuración (Sprint 2, 4.5): estado de los pasos para dejar lista una tienda nueva.

El estado se calcula siempre a partir de los datos reales de UNA empresa; no se guarda un "paso
actual". Así el dueño puede retomar cuando quiera y no hace falta migrar nada.
"""
from django.urls import reverse

from .modulos import modulos_del_plan

from productos.models import Producto

from .models import CuentaBancaria, HorarioAtencion



def _tienda_completa(empresa):
    # Mínimo para vender: nombre visible, dirección de la tienda pública (slug) y un teléfono o
    # WhatsApp con el que el cliente pueda escribir. Nombre y slug se piden al crear la empresa;
    # el teléfono nace vacío y es lo que realmente falta en una empresa nueva.
    return bool(
        (empresa.nombre or '').strip()
        and (empresa.slug or '').strip()
        and (empresa.telefono_whatsapp or '').strip()
    )


def _cuenta_bancaria_completa(empresa):
    # Solo cuentan las activas: son las únicas que ve el cliente al pagar por transferencia.
    return CuentaBancaria.activas_de(empresa).exists()


def _horario_completo(empresa):
    # Abrir Mi Perfil crea los 7 días con el horario inicial (HorarioAtencion.semana), y guardarlos
    # los deja confirmados. Basta con que la empresa tenga filas: sin leerlas no hay horario revisado.
    return HorarioAtencion.objects.filter(empresa=empresa).exists()


def _primer_producto_completo(empresa):
    return Producto.objects.filter(empresa=empresa).exists()


def estado_configuracion(empresa):
    """Estado de los 4 pasos de `empresa` (y solo de ella), en orden.

    Devuelve {'pasos': [...], 'completos': int, 'total': 4, 'faltan_obligatorios': int,
    'obligatorios_completos': bool, 'porcentaje': int}. Cada paso es un dict con codigo, titulo,
    descripcion, obligatorio, completo y url.
    """
    pasos = [
        {
            'codigo': 'tienda',
            'titulo': 'Datos de tu tienda',
            'descripcion': 'Nombre, dirección de la tienda y teléfono o WhatsApp para que tus clientes te escriban.',
            'obligatorio': True,
            'completo': _tienda_completa(empresa),
            'url': reverse('configuracion_tienda'),
        },
        {
            'codigo': 'cuenta_bancaria',
            'titulo': 'Cuenta bancaria',
            'descripcion': 'Agrega una cuenta activa donde tus clientes pagarán por transferencia.',
            'obligatorio': True,
            'completo': _cuenta_bancaria_completa(empresa),
            'url': reverse('cuentas_bancarias'),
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
    de_la_tienda = {'tienda', 'cuenta_bancaria', 'horario'}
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
