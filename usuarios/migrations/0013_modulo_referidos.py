"""Referidos R1a (S2): crea el módulo «referidos» SIN darlo a ningún plan.

A diferencia de 0012, los planes existentes NO lo reciben: el superadmin lo activa por plan o como
adicional. Es repetible, no pisa un módulo existente y no borra nada.
"""
from django.db import migrations


def crear_modulo_referidos(apps, schema_editor):
    ModuloSaaS = apps.get_model('usuarios', 'ModuloSaaS')
    if not ModuloSaaS.objects.filter(codigo__iexact='referidos').exists():
        ModuloSaaS.objects.create(codigo='referidos', nombre='Referidos', icono='bi-people')


class Migration(migrations.Migration):

    dependencies = [
        ('usuarios', '0012_modulos_en_todos_los_planes'),
    ]

    operations = [
        migrations.RunPython(crear_modulo_referidos, migrations.RunPython.noop),
    ]
