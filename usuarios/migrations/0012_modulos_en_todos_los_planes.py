"""Lote 3a: al empezar a exigir los módulos del plan, nadie pierde lo que hoy usa.

Crea los módulos que faltan y se los agrega a TODOS los planes existentes. Después el superadmin
quita desde el panel lo que cada plan no debe incluir. Es repetible y no borra nada.
"""
from django.db import migrations

MODULOS = {
    'ventas': ('Ventas', 'bi-receipt'),
    'productos': ('Productos', 'bi-box-seam'),
    'catalogos': ('Catálogos', 'bi-journal-richtext'),
    'clientes': ('Clientes', 'bi-people'),
    'sorteos': ('Sorteos', 'bi-gift'),
    'tienda': ('Tienda online', 'bi-shop'),
    'reportes': ('Reportes', 'bi-graph-up'),
}


def asegurar_modulos_en_planes(apps, schema_editor):
    ModuloSaaS = apps.get_model('usuarios', 'ModuloSaaS')
    Plan = apps.get_model('empresas', 'Plan')
    modulos = []
    for codigo, (nombre, icono) in MODULOS.items():
        modulo = ModuloSaaS.objects.filter(codigo__iexact=codigo).first()
        if modulo is None:
            modulo = ModuloSaaS.objects.create(codigo=codigo, nombre=nombre, icono=icono)
        modulos.append(modulo)
    for plan in Plan.objects.all():
        plan.modulos.add(*modulos)


class Migration(migrations.Migration):

    dependencies = [
        ('usuarios', '0011_tabla_cache_ratelimit'),
        ('empresas', '0032_umbral_stock_bajo'),
    ]

    operations = [
        migrations.RunPython(asegurar_modulos_en_planes, migrations.RunPython.noop),
    ]
