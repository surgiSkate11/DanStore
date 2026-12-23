"""Pruebas del rediseño «show de TV» de las pantallas de juego: ruleta, cofre y caja misteriosa (T2).

Se verifica por el cliente de pruebas lo que cada pantalla entrega al navegador (botones, enlaces a
los recursos compartidos, ids y funciones que ya usaba la lógica) y, si hay `node`, se comprueba la
sintaxis del JS y el comportamiento real del JS compartido (sonido apagado, movimiento reducido).
"""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import resolve, reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from sorteos.testing import dar_consentimiento_de_sorteos
from sorteos.models import Premio, Sorteo, SorteoPremio
from sorteos.tests_bugs_plantillas import ejecutar_node, extraer_funcion

NODE = shutil.which('node')

TIPOS = ('ruleta', 'cofre', 'caja')

# Ids que el JS existente busca con getElementById: no pueden desaparecer ni cambiar de nombre.
IDS = {
    'ruleta': ['wheelCanvas', 'bulbsContainer', 'mainGrid', 'spinDuration', 'spinCount', 'numPart',
               'numPremios', 'premioBox', 'premioNombre', 'btnSpin', 'prevPage', 'nextPage', 'pageInfo',
               'partList', 'configContainer', 'modal', 'winnerName', 'prizeName', 'btnModalContinue'],
    'cofre': ['mainGrid', 'winnerBanner', 'instructionBanner', 'cofresGrid', 'spinDuration', 'boxDuration',
              'numPart', 'numPremios', 'btnSpin', 'prevPage', 'nextPage', 'pageInfo', 'partList',
              'configContainer', 'modal', 'winnerName', 'prizeName', 'prizeIcon', 'btnModalContinue'],
    'caja': ['mainGrid', 'winnerBanner', 'instructionBanner', 'cajasGrid', 'spinDuration', 'boxDuration',
             'numPart', 'numPremios', 'btnSpin', 'prevPage', 'nextPage', 'pageInfo', 'partList',
             'configContainer', 'modal', 'winnerName', 'prizeName', 'prizeIcon', 'btnModalContinue'],
}

# Funciones del script de cada pantalla (las llaman los onclick, otras funciones o las pruebas existentes).
FUNCIONES = {
    'ruleta': ['init', 'toggleConfig', 'renderBulbs', 'animateBulbs', 'updatePremio', 'renderList', 'prevPage',
               'nextPage', 'setupCanvas', 'draw', 'spin', 'showWinner', 'confetti', 'closeModal',
               'finalizarSorteo', 'register', 'resetBtn', 'getCookie', 'playSound'],
    'cofre': ['init', 'toggleConfig', 'checkValidation', 'renderCofres', 'getCookie', 'spin', 'autoSelectBox',
              'selectCofre', 'registrarResultado', 'showWinnerModal', 'closeModal', 'resetRound', 'renderList',
              'prevPage', 'nextPage', 'confetti', 'playSound'],
    'caja': ['init', 'toggleConfig', 'checkValidation', 'renderCajas', 'getCookie', 'spin', 'autoSelectBox',
             'selectBox', 'registrarResultado', 'showWinnerModal', 'closeModal', 'resetRound', 'renderList',
             'prevPage', 'nextPage', 'confetti', 'playSound'],
}

# Rutas reales de la API de los juegos: (fragmento que debe aparecer en el JS, nombre de la URL).
ENDPOINTS = [
    ('/sorteos/sortear/${sorteoId}/', 'sortear_ganador'),
    ('/sorteos/registrar-resultados/${sorteoId}/', 'registrar_resultado'),
]


def ruta_estatica(relativa):
    ruta = finders.find(relativa)
    return Path(ruta) if ruta else None


def css_compartido():
    ruta = ruta_estatica('css/sorteos_show.css')
    return ruta.read_text(encoding='utf-8') if ruta else ''


def js_compartido():
    ruta = ruta_estatica('js/sorteos_show.js')
    return ruta.read_text(encoding='utf-8') if ruta else ''


def bloque_balanceado(texto, inicio):
    """Texto entre la `{` que sigue a `inicio` y su `}` de cierre."""
    i = texto.index('{', inicio)
    nivel = 0
    for j in range(i, len(texto)):
        if texto[j] == '{':
            nivel += 1
        elif texto[j] == '}':
            nivel -= 1
            if nivel == 0:
                return texto[i + 1:j]
    raise ValueError('llaves sin cerrar')


def etiqueta(html, id_):
    m = re.search(r'<[a-z]+\b[^>]*\bid="%s"[^>]*>' % re.escape(id_), html)
    return m.group(0) if m else None


class JuegosShowBase(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('tienda-show')
        for n in range(6):
            c = Cliente.objects.create(nombre=f'Cliente {n}', ruc_cedula=f'17100000{n:02d}')
            c.empresas.add(self.empresa)
            dar_consentimiento_de_sorteos(c, self.empresa)
        self.sorteos = {}
        for tipo in TIPOS:
            sorteo = Sorteo.objects.create(empresa=self.empresa, nombre=f'Show {tipo}', tipo=tipo, criterio='todos')
            for n in range(3):
                premio = Premio.objects.create(empresa=self.empresa, nombre=f'Premio {tipo} {n}', tipo='producto_gratis')
                SorteoPremio.objects.create(sorteo=sorteo, premio=premio, orden=n, numero_cofre=n + 1)
            self.sorteos[tipo] = sorteo
        self.client.force_login(self.dueno)

    def pagina(self, tipo):
        resp = self.client.get(reverse('ejecutar_sorteo', args=[self.sorteos[tipo].pk]))
        self.assertEqual(resp.status_code, 200, tipo)
        return resp.content.decode('utf-8')

    def scripts_en_linea(self, tipo):
        """Scripts en línea de la pantalla que pertenecen al juego (los que usan `sorteoId`)."""
        bloques = [b for b in re.findall(r'<script>(.*?)</script>', self.pagina(tipo), re.S) if 'sorteoId' in b]
        self.assertTrue(bloques, f'{tipo}: no hay script del juego en línea')
        return bloques

    def script(self, tipo):
        return max(self.scripts_en_linea(tipo), key=len)


class PantallasShowTests(JuegosShowBase):
    def test_cada_pantalla_responde_200_con_el_recurso_compartido(self):
        for tipo in TIPOS:
            with self.subTest(tipo=tipo):
                html = self.pagina(tipo)
                self.assertIn('css/sorteos_show.css', html)
                self.assertIn('js/sorteos_show.js', html)

    def test_los_recursos_compartidos_existen_como_estaticos(self):
        self.assertIsNotNone(ruta_estatica('css/sorteos_show.css'))
        self.assertIsNotNone(ruta_estatica('js/sorteos_show.js'))

    def test_boton_de_sonido_apagado_por_defecto_y_accesible(self):
        for tipo in TIPOS:
            with self.subTest(tipo=tipo):
                boton = etiqueta(self.pagina(tipo), 'btnSonido')
                self.assertIsNotNone(boton, 'falta el botón de sonido')
                self.assertTrue(boton.startswith('<button'), boton)
                self.assertIn('aria-pressed="false"', boton)
                self.assertIn('type="button"', boton)

    def test_boton_de_pantalla_completa_nativo(self):
        for tipo in TIPOS:
            with self.subTest(tipo=tipo):
                boton = etiqueta(self.pagina(tipo), 'btnPantallaCompleta')
                self.assertIsNotNone(boton, 'falta el botón de pantalla completa')
                self.assertTrue(boton.startswith('<button'), boton)
                self.assertIn('type="button"', boton)

    def test_el_resultado_se_anuncia_en_una_region_viva_y_el_modal_es_un_dialogo(self):
        for tipo in TIPOS:
            with self.subTest(tipo=tipo):
                html = self.pagina(tipo)
                self.assertRegex(etiqueta(html, 'showEstado') or '', r'aria-live="polite"')
                modal = etiqueta(html, 'modal')
                self.assertIn('role="dialog"', modal)
                self.assertIn('aria-modal="true"', modal)

    def test_ids_que_usa_la_logica_existente_siguen_presentes(self):
        for tipo in TIPOS:
            html = self.pagina(tipo)
            for id_ in IDS[tipo]:
                with self.subTest(tipo=tipo, id=id_):
                    self.assertIsNotNone(etiqueta(html, id_), f'{tipo}: falta id="{id_}"')

    def test_funciones_que_usa_la_logica_existente_siguen_definidas(self):
        for tipo in TIPOS:
            js = self.script(tipo)
            definidas = set(re.findall(r'function\s+(\w+)\s*\(', js))
            for nombre in FUNCIONES[tipo]:
                with self.subTest(tipo=tipo, funcion=nombre):
                    self.assertIn(nombre, definidas)

    def test_los_onclick_apuntan_a_funciones_definidas(self):
        for tipo in TIPOS:
            html = self.pagina(tipo)
            definidas = set(re.findall(r'function\s+(\w+)\s*\(', self.script(tipo)))
            for llamada in set(re.findall(r'onclick="(\w+)\(', html)):
                if llamada in {'cerrarMenu', 'toggleSidebar'}:  # menú de base.html
                    continue
                with self.subTest(tipo=tipo, onclick=llamada):
                    self.assertIn(llamada, definidas)

    def test_las_llamadas_a_la_api_apuntan_a_rutas_que_existen(self):
        for tipo in TIPOS:
            js = self.script(tipo)
            for fragmento, nombre in ENDPOINTS:
                with self.subTest(tipo=tipo, ruta=fragmento):
                    self.assertIn(fragmento, js)
                    real = resolve(fragmento.replace('${sorteoId}', str(self.sorteos[tipo].pk)))
                    self.assertEqual(real.url_name, nombre)
            with self.subTest(tipo=tipo, ruta='/sorteos/<id>/'):
                self.assertNotRegex(js, r'/sorteos/\$\{sorteoId\}/', f'{tipo}: quedan rutas /sorteos/<id>/ que dan 404')
        with self.subTest(tipo='ruleta', ruta='finalizar y detalle'):
            self.assertIn('/sorteos/finalizar-sorteo/${sorteoId}/', self.script('ruleta'))
            self.assertIn('/sorteos/detalle-sorteo/${sorteoId}/', self.script('ruleta'))

    def test_los_textos_del_juego_estan_en_espanol_con_tuteo(self):
        for tipo in TIPOS:
            with self.subTest(tipo=tipo):
                js = self.script(tipo)
                self.assertNotIn('Intente de nuevo', js)
                self.assertNotIn('Haga clic', js)

    def test_ningun_recurso_nuevo_viene_de_un_cdn(self):
        for ruta in (css_compartido(), js_compartido()):
            self.assertNotRegex(ruta, r'https?://')
        for tipo in TIPOS:
            self.assertNotRegex(self.script(tipo), r'https?://')

    def test_el_script_de_cada_juego_pasa_la_sintaxis_de_node(self):
        if not NODE:
            self.skipTest('node no está disponible')
        for tipo in TIPOS:
            for i, bloque in enumerate(self.scripts_en_linea(tipo)):
                with self.subTest(tipo=tipo, bloque=i), tempfile.TemporaryDirectory() as tmp:
                    ruta = Path(tmp) / 'juego.js'
                    ruta.write_text(bloque, encoding='utf-8')
                    r = subprocess.run([NODE, '--check', str(ruta)], capture_output=True, text=True, timeout=30)
                    self.assertEqual(r.returncode, 0, r.stderr)

    def test_el_js_compartido_pasa_la_sintaxis_de_node(self):
        if not NODE:
            self.skipTest('node no está disponible')
        ruta = ruta_estatica('js/sorteos_show.js')
        self.assertIsNotNone(ruta)
        r = subprocess.run([NODE, '--check', str(ruta)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)


class MovimientoReducidoYFocoTests(TestCase):
    def test_hay_una_regla_prefers_reduced_motion(self):
        css = css_compartido()
        self.assertRegex(css, r'@media\s*\(prefers-reduced-motion:\s*reduce\)')

    def bloque_reducido(self):
        css = css_compartido()
        m = re.search(r'@media\s*\(prefers-reduced-motion:\s*reduce\)', css)
        self.assertIsNotNone(m, 'no hay regla prefers-reduced-motion')
        return bloque_balanceado(css, m.end())

    def test_la_regla_anula_toda_animacion_y_transicion(self):
        bloque = self.bloque_reducido()
        self.assertRegex(bloque, r'\*\s*,\s*\*::before\s*,\s*\*::after\s*\{[^}]*animation:\s*none\s*!important')
        self.assertRegex(bloque, r'transition(-duration)?:\s*(none|0\.?0*1?m?s)[^;]*!important')

    def test_la_regla_cubre_las_animaciones_nuevas(self):
        css = css_compartido()
        bloque = self.bloque_reducido()
        fuera = css.replace(bloque, '')
        nuevas = set(re.findall(r'@keyframes\s+(show-[\w-]+)', fuera))
        self.assertGreaterEqual(len(nuevas), 8, f'se esperaban varias animaciones nuevas: {nuevas}')
        # Todo lo animado sale de la regla universal; los elementos que nacen invisibles y dependen
        # de una animación para aparecer deben quedar visibles con movimiento reducido.
        self.assertRegex(bloque, r'\.p-item\s*\{[^}]*opacity:\s*1')
        for nombre in nuevas:
            self.assertNotRegex(fuera, r'animation(-name)?:[^;]*\b%s\b[^;]*\bforwards\b' % nombre,
                                f'{nombre} usa forwards: usa both para que el estado base sea el visible')

    def test_el_confeti_y_el_destello_no_se_muestran_con_movimiento_reducido(self):
        bloque = self.bloque_reducido()
        self.assertIn('.show-confeti', bloque)
        self.assertIn('.show-destello', bloque)

    def test_foco_visible_y_contraste_alto(self):
        css = css_compartido()
        self.assertIn(':focus-visible', css)
        self.assertRegex(css, r':focus-visible[^{]*\{[^}]*outline:\s*[3-9]px solid')


@unittest.skipUnless(NODE, 'node no está disponible')
class JsCompartidoEnNodeTests(TestCase):
    PRELUDIO = (
        "let contextos = 0;\n"
        "class FakeAudio { constructor() { contextos++; this.state = 'running'; this.currentTime = 0;"
        " this.sampleRate = 8000; this.destination = {}; }\n"
        "  resume() {} createGain() { return {gain: {setValueAtTime(){}, linearRampToValueAtTime(){},"
        " exponentialRampToValueAtTime(){}, cancelScheduledValues(){}}, connect(){}, disconnect(){}}; }\n"
        "  createOscillator() { return {frequency: {setValueAtTime(){}, exponentialRampToValueAtTime(){},"
        " linearRampToValueAtTime(){}}, connect(){}, start(){}, stop(){}, type: ''}; }\n"
        "  createBuffer() { return {getChannelData: () => new Float32Array(8)}; }\n"
        "  createBufferSource() { return {connect(){}, start(){}, stop(){}, buffer: null}; }\n"
        "  createBiquadFilter() { return {connect(){}, frequency: {value: 0, setValueAtTime(){}}, Q: {value: 0}, type: ''}; } }\n"
        "function elemento() { const attrs = {}; return {attrs, style: {setProperty(){}}, textContent: '',"
        " classList: {add(){}, remove(){}, toggle(){}, contains: () => false},"
        " setAttribute(k, v) { attrs[k] = String(v); }, getAttribute: k => attrs[k], addEventListener(){}, focus(){}}; }\n"
    )

    def ejecutar(self, cuerpo, reducido=False):
        codigo = (
            self.PRELUDIO +
            "const window = {AudioContext: FakeAudio, innerWidth: 800, innerHeight: 600, matchMedia: () => ({matches: %s}),"
            " requestAnimationFrame: () => 0, setTimeout, clearTimeout};\n"
            "const documentoTocado = [];\n"
            "const document = new Proxy({}, {get(_, k) { documentoTocado.push(String(k)); throw new Error('document.' + String(k)); }});\n"
            % ('true' if reducido else 'false')
            + js_compartido() + "\n"
            "const S = window.SorteosShow;\n" + cuerpo
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_expone_la_api_del_show(self):
        datos = self.ejecutar(
            "console.log(JSON.stringify(['sound','toggleSound','confetti','flash','tension','drums','countdown',"
            "'mountIntro','announce','reduced','fullscreen','sleep','esc','init'].filter(k => typeof S[k] !== 'function')));")
        self.assertEqual(datos, [])

    def test_el_sonido_esta_apagado_y_no_crea_audio_al_cargar_ni_al_pedir_sonidos(self):
        datos = self.ejecutar(
            "S.sound('tick'); S.sound('win'); S.sound('lose'); S.sound('drum');\n"
            "console.log(JSON.stringify({contextos, activo: S.soundEnabled()}));")
        self.assertEqual(datos, {'contextos': 0, 'activo': False})

    def test_alternar_sonido_actualiza_aria_pressed_y_solo_entonces_suena(self):
        datos = self.ejecutar(
            "const btn = elemento(); btn.attrs['aria-pressed'] = 'false';\n"
            "S.toggleSound(btn);\n"
            "const tras1 = {pressed: btn.attrs['aria-pressed'], activo: S.soundEnabled(), contextos};\n"
            "S.toggleSound(btn);\n"
            "console.log(JSON.stringify({tras1, pressed2: btn.attrs['aria-pressed'], activo2: S.soundEnabled()}));")
        self.assertEqual(datos['tras1'], {'pressed': 'true', 'activo': True, 'contextos': 1})
        self.assertEqual(datos['pressed2'], 'false')
        self.assertFalse(datos['activo2'])

    def test_con_movimiento_reducido_no_hay_confeti_ni_destello_ni_cuenta_atras(self):
        datos = self.ejecutar(
            "S.confetti(); S.flash(); S.drums(true);\n"
            "S.countdown(3).then(() => console.log(JSON.stringify({reducido: S.reduced(), ok: true})));",
            reducido=True)
        self.assertEqual(datos, {'reducido': True, 'ok': True})

    def test_esc_neutraliza_html_en_los_nombres(self):
        datos = self.ejecutar(
            "console.log(JSON.stringify(S.esc('<img src=x onerror=\"alert(1)\">&\\'')));")
        self.assertNotIn('<', datos)
        self.assertNotIn('"', datos)
        self.assertIn('&lt;img', datos)
        self.assertIn('&amp;', datos)


@unittest.skipUnless(NODE, 'node no está disponible')
class ListaDeParticipantesTests(JuegosShowBase):
    def test_render_list_escapa_los_nombres_en_las_tres_pantallas(self):
        for tipo in TIPOS:
            with self.subTest(tipo=tipo):
                js = self.script(tipo)
                codigo = (
                    "const window = {matchMedia: () => ({matches: false})};\n" + js_compartido() + "\n"
                    "const SorteosShow = window.SorteosShow;\n"
                    "const participantes = [{id: 1, nombre: '<img src=x onerror=alert(1)>'}];\n"
                    "let currentPage = 0; const itemsPerPage = 4;\n"
                    "const els = {partList: {innerHTML: ''}, pageInfo: {}, prevPage: {}, nextPage: {}};\n"
                    "const document = {getElementById: id => els[id]};\n"
                    + extraer_funcion(js, 'renderList') +
                    "\nrenderList(); console.log(JSON.stringify(els.partList.innerHTML));\n"
                )
                r = ejecutar_node(codigo)
                self.assertEqual(r.returncode, 0, r.stderr)
                html = json.loads(r.stdout)
                self.assertNotIn('<img', html)
                self.assertIn('&lt;img', html)
