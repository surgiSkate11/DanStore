"""P2 T5 (S8, L5): ubicación gratuita en la dirección guardada: mapa Leaflet local, pin movible y GPS del navegador.

Todo se comprueba sobre respuestas HTTP reales (páginas, cabeceras) y sobre los archivos estáticos que sirve el
proyecto. El comportamiento del navegador (arrastrar el pin, pedir el GPS) no corre aquí: de él se prueba que el
HTML trae lo necesario y que el JS no hace nada fuera de lo acordado.
"""
import re
from decimal import Decimal

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import override_settings

from .models import DireccionEntrega
from .tests_direcciones import Base

LEAFLET = 'vendor/leaflet-1.9.4'
ATRIBUCION = '<a href="https://www.openstreetmap.org/copyright"'
TEXTO_ATRIBUCION = '© OpenStreetMap contributors'
POLITICA_ANTERIOR = 'camera=(), microphone=(), geolocation=(), payment=()'
POLITICA_NUEVA = 'camera=(), microphone=(), geolocation=(self), payment=()'
HOST_MOSAICOS = 'https://*.tile.openstreetmap.org'


def directivas(respuesta, cabecera='Content-Security-Policy-Report-Only'):
    resultado = {}
    for parte in respuesta[cabecera].split(';'):
        trozos = parte.split()
        if trozos:
            resultado[trozos[0]] = trozos[1:]
    return resultado


def leer_estatico(ruta):
    with open(finders.find(ruta), encoding='utf-8') as archivo:
        return archivo.read()


class PaginaConMapaMixin:
    """Lo que toda página con el mapa de la dirección debe traer."""

    def revisar_mapa(self, html):
        self.assertIn(f'/static/{LEAFLET}/leaflet.js', html)
        self.assertIn(f'/static/{LEAFLET}/leaflet.css', html)
        self.assertIn('/static/js/mapa_direccion.js', html)
        self.assertIn(TEXTO_ATRIBUCION, html)
        self.assertIn(ATRIBUCION, html)
        self.assertIn('Usar mi ubicación', html)
        self.assertIn('Quitar ubicación', html)
        self.assertIn('name="latitud"', html)
        self.assertIn('name="longitud"', html)
        # Sin CDN en tiempo de ejecución: ningún <script> ni <link> de otro sitio.
        self.assertNotRegex(html, r'<script[^>]+src="(?:https?:)?//')
        # (el checkout ya trae fuentes y Bootstrap de jsDelivr desde antes; lo que no puede venir de fuera es Leaflet)
        self.assertNotRegex(html, r'(?:https?:)?//[^"\'\s]*leaflet')
        self.assertNotIn('unpkg', html)


class PaginasConMapaTests(PaginaConMapaMixin, Base):
    def setUp(self):
        super().setUp()
        self.ingresar()

    def test_agregar_direccion_trae_el_mapa_local_la_atribucion_y_los_campos(self):
        respuesta = self.client.get(self.url('tienda_mis_direcciones'))
        self.assertEqual(respuesta.status_code, 200)
        self.revisar_mapa(respuesta.content.decode())

    def test_editar_direccion_trae_el_mapa_y_las_coordenadas_guardadas(self):
        direccion = self.direccion(self.ana, predeterminada=True, zona=self.zona)
        DireccionEntrega.objects.filter(pk=direccion.pk).update(latitud=Decimal('-2.170998'),
                                                                longitud=Decimal('-79.922359'))
        respuesta = self.client.get(self.url('tienda_direccion_editar', direccion.pk))
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        self.revisar_mapa(html)
        self.assertIn('value="-2.170998"', html)
        self.assertIn('value="-79.922359"', html)

    def test_la_entrada_manual_sigue_en_el_formulario_sin_javascript(self):
        """Latitud y longitud son campos de texto del formulario, no solo del mapa: si el JS falla se escriben a mano."""
        html = self.client.get(self.url('tienda_mis_direcciones')).content.decode()
        for nombre in ('latitud', 'longitud'):
            entrada = re.search(rf'<input[^>]*name="{nombre}"[^>]*>', html).group(0)
            self.assertNotIn('type="hidden"', entrada)
            self.assertNotIn('disabled', entrada)
        # El bloque del mapa está oculto hasta que el JS confirma que Leaflet cargó.
        self.assertRegex(html, r'<div[^>]*data-mapa-direccion[^>]*\bhidden\b')

    def test_la_atribucion_visible_esta_en_el_html_y_no_solo_en_el_js(self):
        html = self.client.get(self.url('tienda_mis_direcciones')).content.decode()
        self.assertRegex(html, r'<a href="https://www\.openstreetmap\.org/copyright"[^>]*>© OpenStreetMap contributors</a>')

    def test_las_paginas_sin_direccion_no_cargan_leaflet(self):
        for nombre in ('tienda_mi_cuenta', 'tienda_mis_pedidos'):
            html = self.client.get(self.url(nombre)).content.decode()
            self.assertNotIn('leaflet', html.lower(), nombre)

    # --- PRESERVE: el formulario sigue guardando con y sin ubicación ---------------------------------------
    def test_guardar_solo_con_la_direccion_a_mano_sigue_funcionando(self):
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos())
        self.assertEqual(respuesta.status_code, 302)
        direccion = DireccionEntrega.objects.get(cuenta=self.ana)
        self.assertIsNone(direccion.latitud)
        self.assertIsNone(direccion.longitud)

    def test_guardar_con_lo_que_escribe_el_mapa_redondea_a_seis_decimales(self):
        respuesta = self.client.post(self.url('tienda_direccion_nueva'),
                                     self.datos(latitud='-2.1709983', longitud='-79.9223591'))
        self.assertEqual(respuesta.status_code, 302)
        direccion = DireccionEntrega.objects.get(cuenta=self.ana)
        self.assertEqual((direccion.latitud, direccion.longitud), (Decimal('-2.170998'), Decimal('-79.922359')))


class CheckoutConMapaTests(PaginaConMapaMixin, Base):
    def test_el_checkout_con_sesion_trae_el_mapa_en_la_direccion_nueva(self):
        self.ingresar()
        html = self.client.get(self.url('tienda_publica')).content.decode()
        self.revisar_mapa(html)
        self.assertRegex(html, r'<input[^>]*type="hidden"[^>]*name="latitud"|<input[^>]*name="latitud"[^>]*type="hidden"')

    def test_el_checkout_de_invitado_no_cambia_y_no_carga_leaflet(self):
        html = self.client.get(self.url('tienda_publica')).content.decode()
        self.assertNotIn('leaflet', html.lower())
        self.assertNotIn('name="latitud"', html)


class ArchivosEstaticosTests(Base):
    def test_leaflet_esta_alojado_en_el_proyecto_con_su_licencia_y_sus_imagenes(self):
        for ruta in ('leaflet.js', 'leaflet.css', 'LICENSE', 'images/marker-icon.png', 'images/marker-icon-2x.png',
                     'images/marker-shadow.png', 'images/layers.png', 'images/layers-2x.png'):
            self.assertIsNotNone(finders.find(f'{LEAFLET}/{ruta}'), ruta)
        self.assertIn('Leaflet 1.9.4', leer_estatico(f'{LEAFLET}/leaflet.js')[:400])

    def test_no_se_copiaron_mapas_de_codigo_ni_fuentes(self):
        for ruta in ('leaflet.js.map', 'leaflet-src.js', 'leaflet-src.esm.js', 'leaflet-src.js.map'):
            self.assertIsNone(finders.find(f'{LEAFLET}/{ruta}'), ruta)

    def test_el_js_del_mapa_no_geocodifica_ni_autocompleta_ni_llama_a_otros_sitios(self):
        js = leer_estatico('js/mapa_direccion.js')
        minusculas = js.lower()
        for prohibido in ('nominatim', 'geocod', 'autocomplete', 'fetch(', 'xmlhttprequest', 'sendbeacon', 'websocket'):
            self.assertNotIn(prohibido, minusculas, prohibido)
        # Los únicos sitios que nombra: los mosaicos y la atribución de OpenStreetMap.
        sitios = set(re.findall(r'https?://[^/\s\'"`]+', js))
        self.assertLessEqual(sitios, {'https://{s}.tile.openstreetmap.org', 'https://www.openstreetmap.org'})
        self.assertIn('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', js)
        self.assertIn('navigator.geolocation', js)
        self.assertNotIn('watchPosition', js)

    def test_el_js_trae_los_mensajes_en_espanol_para_el_gps(self):
        js = leer_estatico('js/mapa_direccion.js')
        self.assertIn('No diste permiso', js)
        self.assertIn('no permite obtener la ubicación', js)

    def test_el_aviso_al_quitar_el_pin_sirve_para_cualquier_pantalla(self):
        # El mapa también lo usa la pantalla del negocio: el aviso no habla de «la dirección».
        js = leer_estatico('js/mapa_direccion.js')
        self.assertIn("'Ubicación quitada. Se guardará sin ubicación en el mapa.'", js)
        self.assertNotIn('La dirección se guardará sin ubicación', js)

    def test_los_controles_del_mapa_tienen_textos_en_espanol(self):
        js = leer_estatico('js/mapa_direccion.js')
        # Leaflet trae «Zoom in», «Zoom out» y «Marker» en inglés si no se le pasan los textos.
        self.assertIn('zoomControl: false', js)
        self.assertIn("zoomInTitle: 'Acercar'", js)
        self.assertIn("zoomOutTitle: 'Alejar'", js)
        self.assertIn("alt: 'Ubicación de la dirección'", js)


class CabecerasConMapaTests(Base):
    def paginas(self):
        self.ingresar()
        return [self.client.get(self.url('tienda_mis_direcciones')), self.client.get(self.url('tienda_publica'))]

    def test_permissions_policy_permite_la_geolocalizacion_solo_del_mismo_origen(self):
        for respuesta in self.paginas():
            self.assertEqual(respuesta['Permissions-Policy'], POLITICA_NUEVA)

    def test_permissions_policy_solo_cambio_geolocation(self):
        antes = dict(p.split('=', 1) for p in POLITICA_ANTERIOR.split(', '))
        despues = dict(p.split('=', 1) for p in settings.PERMISSIONS_POLICY.split(', '))
        self.assertEqual(antes.pop('geolocation'), '()')
        self.assertEqual(despues.pop('geolocation'), '(self)')
        self.assertEqual(antes, despues)
        self.assertEqual(settings.PERMISSIONS_POLICY, POLITICA_NUEVA)

    def test_csp_deja_cargar_los_mosaicos_de_osm_y_nada_mas_cambia(self):
        for respuesta in self.paginas():
            csp = directivas(respuesta)
            self.assertEqual(csp['img-src'], ["'self'", 'data:', 'blob:', 'https://res.cloudinary.com', HOST_MOSAICOS])
            self.assertNotIn(HOST_MOSAICOS, ' '.join(csp['script-src'] + csp['connect-src'] + csp['default-src']))
            self.assertEqual(csp['connect-src'], ["'self'"])
            self.assertEqual(csp['default-src'], ["'self'"])
            self.assertEqual(csp['script-src'],
                             ["'self'", "'unsafe-inline'", 'https://cdn.jsdelivr.net', 'https://code.jquery.com'])

    def test_csp_en_modo_bloqueo_tambien_deja_los_mosaicos(self):
        base = settings.CSP_POLITICA
        with override_settings(CONTENT_SECURITY_POLICY=base, CONTENT_SECURITY_POLICY_REPORT_ONLY=None):
            self.ingresar()
            respuesta = self.client.get(self.url('tienda_mis_direcciones'))
        self.assertIn(HOST_MOSAICOS, directivas(respuesta, 'Content-Security-Policy')['img-src'])
