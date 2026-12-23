"""Sidebar sin parpadeo al navegar (T1 · S1-S3 de odd/tasks/sidebar-sin-parpadeo.md).

El servidor deja abierto SOLO el grupo de la página actual; el JS no restaura grupos guardados
(eso abría grupos después del primer pintado) y no hay animación mientras carga la página.
"""
import re
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse

from dashboard.tests_menu_lateral import BaseMenu, botones_de_grupo, listas_de_grupos
from tiendita_project.tests_interfaz import analizar

RAIZ = Path(settings.BASE_DIR)
CSS = RAIZ / 'static' / 'css' / 'styles.css'
JS = RAIZ / 'static' / 'js' / 'interfaz.js'
BASE = RAIZ / 'templates' / 'base.html'
GRUPOS = ('productos', 'catalogos', 'clientes', 'ventas', 'sorteos', 'tienda')

# nombre de URL -> grupo que debe quedar abierto (None: ninguno, Inicio y Reportes no son acordeón).
PAGINAS = (
    ('dashboard_router', None),
    ('tenant_reportes', None),
    ('lista_productos', 'productos'),
    ('crear_producto', 'productos'),
    ('lista_ventas', 'ventas'),
    ('lista_deudas', 'ventas'),
    ('lista_clientes', 'clientes'),
    ('datos_tienda', 'tienda'),
    ('diseno_tienda', 'tienda'),
    ('horarios_tienda', 'tienda'),
)


class GrupoAbiertoDesdeElServidorTests(BaseMenu):
    def test_solo_el_grupo_de_la_pagina_llega_abierto_y_los_demas_cerrados(self):
        for nombre, abierto in PAGINAS:
            with self.subTest(pagina=nombre):
                respuesta = self.client.get(reverse(nombre), follow=True)
                self.assertEqual(respuesta.status_code, 200)
                pagina = analizar(respuesta)
                listas = listas_de_grupos(pagina)
                botones = {b['aria-controls']: b for b in botones_de_grupo(pagina)}
                for grupo in GRUPOS:
                    id_ = f'grupo-{grupo}'
                    if grupo == abierto:
                        self.assertEqual(botones[id_]['aria-expanded'], 'true', id_)
                        self.assertNotIn('hidden', listas[id_], id_)
                    else:
                        self.assertEqual(botones[id_]['aria-expanded'], 'false', id_)
                        self.assertIn('hidden', listas[id_], id_)

    def test_el_cuerpo_del_grupo_activo_lleva_data_abierto_true_en_el_html(self):
        html = self.client.get(reverse('lista_productos')).content.decode()
        self.assertRegex(html, r'<div class="ds-grupo__cuerpo" data-abierto="true">\s*<ul class="ds-lista" id="grupo-productos">')
        self.assertRegex(html, r'<div class="ds-grupo__cuerpo" data-abierto="false">\s*<ul class="ds-lista" id="grupo-ventas" hidden>')


class SinAnimacionAlCargarTests(SimpleTestCase):
    def test_el_head_pone_ds_sin_animacion_en_html_antes_de_cargar_los_estilos(self):
        base = BASE.read_text(encoding='utf-8')
        self.assertIn('ds-sin-animacion', base)
        self.assertLess(base.index('ds-sin-animacion'), base.index("css/styles.css"))
        self.assertRegex(base, r"classList\.add\('ds-sin-animacion'\)")

    def test_el_css_anula_las_transiciones_del_menu_mientras_dura_la_clase(self):
        css = CSS.read_text(encoding='utf-8')
        bloque = re.search(r'html\.ds-sin-animacion[^{]*\{[^}]*transition: none !important;', css)
        self.assertIsNotNone(bloque, 'falta la regla que anula las transiciones durante la carga')
        for pieza in ('.ds-grupo__cuerpo', '.ds-grupo__flecha', '.ds-shell', '#ds-menu'):
            self.assertIn(pieza, css[css.index('html.ds-sin-animacion'):])

    def test_el_js_quita_la_clase_despues_del_primer_cuadro(self):
        js = JS.read_text(encoding='utf-8')
        self.assertIn("classList.remove('ds-sin-animacion')", js)
        self.assertIn('requestAnimationFrame', js)

    def test_la_animacion_manual_y_reduced_motion_se_conservan(self):
        css = CSS.read_text(encoding='utf-8')
        self.assertIn('transition: grid-template-rows 200ms ease;', css)
        self.assertIn('transition: transform 200ms ease;', css)
        self.assertRegex(css, r'\.ds-shell, \.ds-grupo__cuerpo, \.ds-grupo__flecha \{ transition: none; \}')
        self.assertIn('prefers-reduced-motion', JS.read_text(encoding='utf-8'))


class SinPersistenciaPorGrupoTests(SimpleTestCase):
    def test_el_js_no_guarda_ni_lee_el_estado_abierto_de_cada_grupo(self):
        js = JS.read_text(encoding='utf-8')
        self.assertNotIn('ds.menu.grupos', js)
        self.assertNotIn('leerGrupos', js)
        self.assertNotIn('guardados', js)
        self.assertEqual(len(re.findall(r'guardarAlmacen\(', js)), 2)  # definición + el modo del menú
        self.assertIn("'ds.menu'", js)  # los 3 estados del menú siguen en localStorage

    def test_el_js_no_reaplica_el_estado_de_los_grupos_al_cargar(self):
        js = JS.read_text(encoding='utf-8')
        inicio = js[js.index('function iniciarGrupos'):js.index('// Tooltip del modo iconos')]
        self.assertNotRegex(inicio, r'reaplicar\(false\);\s*return function')

    @skipUnless(shutil.which('node'), 'node no está instalado')
    def test_el_js_tiene_sintaxis_valida(self):
        r = subprocess.run([shutil.which('node'), '--check', str(JS)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
