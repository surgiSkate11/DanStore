"""Las pantallas de juego llaman a la API con rutas que existen en sorteos/urls.py.

semaforo.html y ranking.html llamaban a /sorteos/<id>/sortear/, /registrar/ y
/sorteos/<id>/, que no existen y daban 404 al jugar.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import Resolver404, resolve

JUEGOS = ('ruleta', 'cofre', 'caja_misteriosa', 'semaforo', 'ranking')
RUTA = re.compile(r'`(/sorteos/[^`]*\$\{sorteoId\}[^`]*)`')


def plantilla(nombre):
    return (Path(settings.BASE_DIR) / 'templates' / 'sorteos' / f'{nombre}.html').read_text(encoding='utf-8')


class RutasDeLosJuegosTests(SimpleTestCase):
    def test_todas_las_rutas_de_la_api_existen(self):
        for juego in JUEGOS:
            rutas = RUTA.findall(plantilla(juego))
            with self.subTest(juego=juego):
                self.assertTrue(rutas, f'{juego}: no se encontraron llamadas a la API')
            for ruta in rutas:
                with self.subTest(juego=juego, ruta=ruta):
                    try:
                        resolve(ruta.replace('${sorteoId}', '1'))
                    except Resolver404:
                        self.fail(f'{juego}: {ruta} no existe en sorteos/urls.py')

    def test_semaforo_y_ranking_usan_las_rutas_reales(self):
        for juego in ('semaforo', 'ranking'):
            with self.subTest(juego=juego):
                html = plantilla(juego)
                self.assertIn('/sorteos/registrar-resultados/${sorteoId}/', html)
                self.assertIn('/sorteos/detalle-sorteo/${sorteoId}/', html)
        self.assertIn('/sorteos/sortear/${sorteoId}/', plantilla('semaforo'))
