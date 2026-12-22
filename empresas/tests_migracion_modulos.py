"""Lote 3a: la migración de datos conserva el acceso actual (decisión del dueño, 2026-12-13)."""
import importlib

from django.apps import apps
from django.test import TestCase

from empresas.models import Plan
from usuarios.models import ModuloSaaS

migracion = importlib.import_module('usuarios.migrations.0012_modulos_en_todos_los_planes')
# Los módulos que conoce ESA migración (los que existían entonces); los módulos nuevos, como 'referidos', no se
# reparten solos a los planes existentes.
CODIGOS_MODULOS = tuple(migracion.MODULOS)


class MigracionModulosTests(TestCase):
    def test_crea_los_modulos_que_faltan_y_los_da_a_todos_los_planes(self):
        ModuloSaaS.objects.filter(codigo__in=CODIGOS_MODULOS).delete()
        ModuloSaaS.objects.create(codigo='ventas', nombre='Mis ventas')  # existente: no se pisa
        basico = Plan.objects.create(nombre='Básico')
        pro = Plan.objects.create(nombre='Pro')
        migracion.asegurar_modulos_en_planes(apps, None)
        self.assertEqual(set(ModuloSaaS.objects.values_list('codigo', flat=True)) & set(CODIGOS_MODULOS),
                         set(CODIGOS_MODULOS))
        self.assertEqual(ModuloSaaS.objects.get(codigo='ventas').nombre, 'Mis ventas')
        for plan in (basico, pro):
            self.assertEqual(set(plan.modulos.values_list('codigo', flat=True)), set(CODIGOS_MODULOS))

    def test_es_repetible(self):
        plan = Plan.objects.create(nombre='Pro')
        migracion.asegurar_modulos_en_planes(apps, None)
        migracion.asegurar_modulos_en_planes(apps, None)
        self.assertEqual(plan.modulos.count(), len(CODIGOS_MODULOS))
        self.assertEqual(ModuloSaaS.objects.filter(codigo='tienda').count(), 1)
