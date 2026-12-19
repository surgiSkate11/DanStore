"""Scroll del punto de venta (odd/tasks/lote-2-diseno.md, T4, S4).

Un solo scroll en el panel «Venta actual», el total y «Guardar» a mano en la tablet
(la hoja inferior llega hasta 991.98 px) y alto con 100dvh en el celular.
"""
import re

from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno


def css_punto_venta():
    with open(finders.find('css/punto_venta.css'), encoding='utf-8') as archivo:
        return re.sub(r'/\*.*?\*/', '', archivo.read(), flags=re.S)


def bloque_media(texto, consulta):
    """Contenido de la primera @media con esa consulta (llaves balanceadas)."""
    inicio = texto.index('{', texto.index(f'@media {consulta}')) + 1
    nivel, i = 1, inicio
    while nivel:
        nivel += {'{': 1, '}': -1}.get(texto[i], 0)
        i += 1
    return texto[inicio:i - 1]


def reglas(texto, selector):
    """Cuerpos de las reglas cuyo selector termina exactamente en `selector`."""
    return [c for s, c in re.findall(r'([^{}]+)\{([^{}]*)\}', texto) if s.strip().endswith(selector)]


class PuntoDeVentaCssTests(TestCase):
    def test_la_lista_de_productos_no_tiene_scroll_propio(self):
        for cuerpo in reglas(css_punto_venta(), '.pv-items-wrap'):
            self.assertNotIn('max-height', cuerpo)
            self.assertNotIn('overflow', cuerpo)

    def test_el_buscador_de_clientes_no_agrega_otro_scroll(self):
        cuerpos = reglas(css_punto_venta(), '.search-results-dropdown')
        self.assertTrue(cuerpos)
        self.assertTrue(any('max-height: none' in c and 'overflow: visible' in c for c in cuerpos))

    def test_el_scroll_del_panel_no_se_pasa_a_la_pagina(self):
        cuerpos = reglas(css_punto_venta(), '.pv-side-body')
        self.assertTrue(any('overscroll-behavior: contain' in c for c in cuerpos))

    def test_el_alto_del_panel_usa_dvh_con_respaldo_vh(self):
        cuerpos = [c for c in reglas(css_punto_venta(), '.pv-side') if 'max-height' in c]
        self.assertTrue(cuerpos)
        for cuerpo in cuerpos:
            if 'max-height: none' in cuerpo:
                continue
            self.assertIn('100dvh', cuerpo)
            self.assertLess(cuerpo.index('100vh'), cuerpo.index('100dvh'))

    def test_la_hoja_inferior_y_la_barra_llegan_a_la_tablet(self):
        bloque = bloque_media(css_punto_venta(), '(max-width: 991.98px)')
        self.assertTrue(reglas(bloque, '.pv-bar'))
        self.assertTrue(reglas(bloque, '.pv-side.is-open'))
        # La hoja ya no queda estática debajo del catálogo.
        self.assertFalse(any('position: static' in c for c in reglas(bloque, '.pv-side')))

    def test_la_paginacion_no_esconde_la_primera_fila_bajo_la_barra_superior(self):
        self.assertTrue(any('scroll-margin-top' in c for c in reglas(css_punto_venta(), '.pv-grid')))


class PuntoDeVentaPantallaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-scroll')

    def test_el_panel_se_comporta_como_hoja_hasta_la_tablet(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('crear_venta'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "matchMedia('(max-width: 991.98px)')")
        self.assertNotContains(respuesta, "matchMedia('(max-width: 576px)')")
        self.assertContains(respuesta, 'id="pvBar"')
