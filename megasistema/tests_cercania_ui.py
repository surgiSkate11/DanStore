"""Detalles de interfaz de F5 marcados por la revisión nativa y GGA.

- La barra «Ordenar por cercanía» nace oculta y solo el script la muestra: no puede llevar `d-flex`
  junto con `hidden`, porque `display:flex!important` de Bootstrap le gana a `[hidden]`.
- El crédito del mapa va en español.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BASE = Path(settings.BASE_DIR)


def leer(ruta):
    return (BASE / ruta).read_text(encoding='utf-8')


class BarraDeCercaniaTests(SimpleTestCase):
    def test_la_barra_oculta_no_lleva_d_flex(self):
        html = leer('templates/megasistema/directorio/_lista.html')
        barra = re.search(r'<div[^>]*data-cercania-barra[^>]*>', html).group(0)
        self.assertIn('hidden', barra)
        self.assertNotIn('d-flex', barra)

    def test_el_script_la_muestra_como_flex(self):
        js = leer('static/megasistema/cercania.js')
        self.assertRegex(js, r"barra\.classList\.add\('d-flex'\)")


class CreditoDelMapaTests(SimpleTestCase):
    def test_el_credito_del_mapa_esta_en_espanol(self):
        html = leer('templates/megasistema/_mapa_negocio.html')
        self.assertIn('colaboradores de OpenStreetMap', html)
        self.assertNotIn('OpenStreetMap contributors', html)
