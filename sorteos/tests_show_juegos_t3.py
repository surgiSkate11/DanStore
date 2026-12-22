"""Pruebas T3 (sorteos «show de TV»): rediseño de los juegos semáforo y ranking.

Se verifica la página renderizada con el cliente de pruebas y el código fuente de las
plantillas. Si hay `node`, el JS en línea se comprueba de verdad (sintaxis y comportamiento);
las comprobaciones estructurales corren siempre.
"""
import json
import re
import shutil
import tempfile
import subprocess
from pathlib import Path

from django.template.loader import get_template
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from sorteos.testing import dar_consentimiento_de_sorteos
from sorteos.models import Premio, Sorteo, SorteoPremio
from sorteos.tests_bugs_plantillas import ejecutar_node, extraer_funcion

NODE = shutil.which('node')
BOM = b'\xef\xbb\xbf'
MOJIBAKE = ['Ã³', 'Ã¡', 'Ã©', 'Ã±', 'Ã­', 'Ãº', 'Ã', 'Â', 'â€', 'ðŸ']
REDUCIDO = '@media (prefers-reduced-motion: reduce)'


def quitar_bloque(texto, inicio):
    """Texto interno del bloque `{ ... }` que abre en la primera llave tras `inicio`, y su rango."""
    i = texto.index('{', inicio)
    nivel = 0
    for j in range(i, len(texto)):
        if texto[j] == '{':
            nivel += 1
        elif texto[j] == '}':
            nivel -= 1
            if nivel == 0:
                return texto[i + 1:j], (inicio, j + 1)
    raise AssertionError('llaves sin balancear')


def partir_css(fuente):
    """Devuelve (css_fuera_de_reducido, css_dentro_de_reducido) de los <style> de la plantilla."""
    css = '\n'.join(re.findall(r'<style>(.*?)</style>', fuente, re.S))
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    dentro = []
    while REDUCIDO in css:
        inicio = css.index(REDUCIDO)
        interno, (a, b) = quitar_bloque(css, inicio)
        dentro.append(interno)
        css = css[:a] + css[b:]
    return css, '\n'.join(dentro)


def sin_keyframes(css):
    while '@keyframes' in css:
        inicio = css.index('@keyframes')
        _, (a, b) = quitar_bloque(css, inicio)
        css = css[:a] + css[b:]
    return css


def normalizar(selector):
    return re.sub(r'\s+', ' ', selector).strip()


class ShowBase(TestCase):
    tipo = None
    plantilla = None

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('tienda-show-t3')
        for n in range(6):
            c = Cliente.objects.create(nombre=f'Cliente {n}', ruc_cedula=f'17100000{n:02d}')
            c.empresas.add(self.empresa)
            dar_consentimiento_de_sorteos(c, self.empresa)
        self.sorteo = Sorteo.objects.create(
            empresa=self.empresa, nombre='Sorteo show', tipo=self.tipo, criterio='todos',
        )
        for n in range(3):
            premio = Premio.objects.create(empresa=self.empresa, nombre=f'Premio {n}', tipo='producto_gratis')
            SorteoPremio.objects.create(sorteo=self.sorteo, premio=premio, orden=n, numero_cofre=n + 1)
        self.client.force_login(self.dueno)

    def respuesta(self):
        return self.client.get(reverse('ejecutar_sorteo', args=[self.sorteo.pk]))

    def pagina(self):
        resp = self.respuesta()
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode('utf-8')

    def script(self):
        bloques = re.findall(r'<script>(.*?)</script>', self.pagina(), re.S)
        self.assertTrue(bloques, 'la página no tiene <script> en línea')
        return max(bloques, key=len)

    def bytes_plantilla(self):
        return Path(get_template(self.plantilla).origin.name).read_bytes()

    def fuente(self):
        return self.bytes_plantilla().decode('utf-8')


class ComunShow:
    """Pruebas que valen igual para semáforo y ranking."""

    ids = ()
    funciones = ()
    endpoints = ()
    reducido_oculto = ()
    funcion_confeti = None

    def test_responde_200_al_dueno(self):
        self.assertEqual(self.respuesta().status_code, 200)

    def test_boton_de_sonido_es_nativo_y_arranca_apagado(self):
        html = self.pagina()
        etiqueta = re.search(r'<button\b[^>]*\bid="btnSonido"[^>]*>', html)
        self.assertIsNotNone(etiqueta, 'falta <button id="btnSonido">')
        self.assertIn('aria-pressed="false"', etiqueta.group(0))
        self.assertIn('type="button"', etiqueta.group(0))
        self.assertRegex(etiqueta.group(0), r'aria-label="[^"]+"')

    def test_boton_de_pantalla_completa_es_nativo(self):
        html = self.pagina()
        etiqueta = re.search(r'<button\b[^>]*\bid="btnPantallaCompleta"[^>]*>', html)
        self.assertIsNotNone(etiqueta, 'falta <button id="btnPantallaCompleta">')
        self.assertRegex(etiqueta.group(0), r'aria-label="[^"]+"')
        self.assertIn('requestFullscreen', self.script())

    def test_el_sonido_no_se_inicia_solo(self):
        js = self.script()
        for nombre in ('spin', 'iniciarRevelacion'):
            cuerpo = extraer_funcion(js, nombre)
            if cuerpo is not None:
                self.assertNotIn('initAudio', cuerpo, f'{nombre}() no debe activar el audio por su cuenta')
        self.assertIn('let sonidoActivo = false', js)

    def test_reduced_motion_declarado_en_css_y_js(self):
        _, reducido = partir_css(self.fuente())
        self.assertTrue(reducido.strip(), f'falta {REDUCIDO}')
        self.assertRegex(reducido, r'animation\s*:\s*none\s*!important')
        self.assertRegex(reducido, r'transition(-duration)?\s*:\s*(none|0(\.0+1)?m?s)')
        self.assertIn("matchMedia('(prefers-reduced-motion: reduce)')", self.script())

    def test_reduced_motion_cubre_cada_animacion(self):
        css, reducido = partir_css(self.fuente())
        reducido_norm = normalizar(reducido)
        sueltas = []
        for selector, cuerpo in re.findall(r'([^{}]+)\{([^{}]*)\}', sin_keyframes(css)):
            if re.search(r'\banimation\s*:', cuerpo) and not re.search(r'\banimation\s*:\s*none', cuerpo):
                for s in selector.split(','):
                    if normalizar(s) not in reducido_norm:
                        sueltas.append(normalizar(s))
        self.assertEqual(sueltas, [], 'animaciones sin regla en prefers-reduced-motion')

    def test_reduced_motion_deja_visibles_los_elementos_que_nacen_ocultos(self):
        _, reducido = partir_css(self.fuente())
        for selector in self.reducido_oculto:
            regla = re.search(re.escape(selector) + r'[^{}]*\{([^{}]*)\}', reducido)
            self.assertIsNotNone(regla, f'{selector} sin regla de movimiento reducido')
            self.assertRegex(regla.group(1), r'opacity\s*:\s*1')

    def test_foco_visible_y_botones_nativos(self):
        css, _ = partir_css(self.fuente())
        self.assertIn(':focus-visible', css)
        self.assertNotRegex(self.fuente(), r'<div[^>]*\bonclick=')

    def test_sin_mojibake_ni_bom_y_utf8_estricto(self):
        datos = self.bytes_plantilla()
        self.assertFalse(datos.startswith(BOM))
        texto = datos.decode('utf-8')
        for malo in MOJIBAKE:
            self.assertNotIn(malo, texto, f'mojibake «{malo}» en {self.plantilla}')

    def test_ids_y_funciones_usadas_siguen_en_su_sitio(self):
        html = self.pagina()
        for ident in self.ids:
            self.assertRegex(html, r'\bid="%s"' % re.escape(ident), f'falta id="{ident}"')
        js = self.script()
        for nombre in self.funciones:
            self.assertIsNotNone(extraer_funcion(js, nombre), f'falta function {nombre}()')

    def test_endpoints_y_enlace_de_regreso_no_cambian(self):
        js = self.script()
        for ruta in self.endpoints:
            self.assertIn(ruta, js)
        self.assertIn(reverse('detalle_sorteo', args=[self.sorteo.pk]), self.pagina())

    def test_sin_cdn_ni_recursos_externos_nuevos(self):
        self.assertNotRegex(self.fuente(), r'https?://')

    def test_textos_en_tuteo(self):
        fuente = self.fuente()
        for usted in ('Intente', 'Ingrese', 'Presione', 'Haga clic'):
            self.assertNotIn(usted, fuente)

    def test_el_script_pasa_la_sintaxis_de_node(self):
        if not NODE:
            self.skipTest('node no está disponible')
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / 'juego.js'
            ruta.write_text(self.script(), encoding='utf-8')
            r = subprocess.run([NODE, '--check', str(ruta)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def trozo_confeti(self, js):
        inicio = re.search(r'\bconst\s+cols\b', js).start()
        ultima = extraer_funcion(js, self.funcion_confeti_final)
        return extraer_funcion(js, 'sinMovimiento') + '\n' + js[inicio:js.index(ultima) + len(ultima)]

    def test_confeti_con_movimiento_reducido_no_crea_piezas(self):
        if not NODE:
            self.skipTest('node no está disponible')
        codigo = (
            "const creados = [];\n"
            "const window = {matchMedia: () => ({matches: true})};\n"
            "const document = {createElement: () => { const e = {style:{}, remove(){}}; creados.push(e); return e; },"
            " body:{appendChild(){}}};\n"
            "const setTimeout = fn => fn();\n"
            + self.trozo_confeti(self.script()) +
            f"\n{self.funcion_confeti}();\nconsole.log(JSON.stringify({{n: creados.length}}));\n"
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)['n'], 0)

    def test_confeti_sin_preferencia_de_movimiento_crea_piezas_con_paleta(self):
        if not NODE:
            self.skipTest('node no está disponible')
        codigo = (
            "const creados = [];\n"
            "const window = {matchMedia: () => ({matches: false})};\n"
            "const document = {createElement: () => { const e = {style:{}, remove(){}}; creados.push(e); return e; },"
            " body:{appendChild(){}}};\n"
            "const setTimeout = fn => fn();\n"
            + self.trozo_confeti(self.script()) +
            f"\n{self.funcion_confeti}();\n"
            "console.log(JSON.stringify({n: creados.length, fondos: [...new Set(creados.map(e => e.style.background))]}));\n"
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        datos = json.loads(r.stdout)
        self.assertGreaterEqual(datos['n'], 50)
        self.assertTrue(all(re.fullmatch(r'#[0-9a-f]{6}', f) for f in datos['fondos']), datos['fondos'])

    def test_el_sonido_arranca_apagado_y_el_boton_lo_alterna_en_node(self):
        if not NODE:
            self.skipTest('node no está disponible')
        js = self.script()
        codigo = (
            "const contextos = [];\n"
            "const param = {setValueAtTime(){}, linearRampToValueAtTime(){}, exponentialRampToValueAtTime(){}};\n"
            "class FakeCtx { constructor(){ contextos.push(this); this.state = 'running'; this.currentTime = 0;"
            " this.sampleRate = 8000; this.destination = {}; }\n"
            " resume(){}\n"
            " createGain(){ return {gain: param, connect(){}}; }\n"
            " createOscillator(){ return {frequency: param, connect(){}, start(){}, stop(){}}; }\n"
            " createBiquadFilter(){ return {frequency: {}, connect(){}}; }\n"
            " createBuffer(){ return {getChannelData: () => new Float32Array(8)}; }\n"
            " createBufferSource(){ return {connect(){}, start(){}, stop(){}}; } }\n"
            "const window = {AudioContext: FakeCtx};\n"
            "const el = {attrs: {}, textContent: '', className: '', setAttribute(k, v){ this.attrs[k] = v; }};\n"
            "const document = {getElementById: () => el};\n"
            "let sonidoActivo = false; let audioCtx;\n"
            + extraer_funcion(js, 'initAudio') + "\n"
            + extraer_funcion(js, 'playSound') + "\n"
            + extraer_funcion(js, 'alternarSonido') + "\n"
            "playSound('tick'); const apagado = contextos.length;\n"
            "alternarSonido(); const activo = [sonidoActivo, el.attrs['aria-pressed'], contextos.length];\n"
            "alternarSonido(); const otraVez = [sonidoActivo, el.attrs['aria-pressed']];\n"
            "console.log(JSON.stringify({apagado, activo, otraVez}));\n"
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        datos = json.loads(r.stdout)
        self.assertEqual(datos['apagado'], 0)
        self.assertEqual(datos['activo'], [True, 'true', 1])
        self.assertEqual(datos['otraVez'], [False, 'false'])


class SemaforoShowTests(ComunShow, ShowBase):
    tipo = 'semaforo'
    plantilla = 'sorteos/semaforo.html'
    funcion_confeti = 'confetti'
    funcion_confeti_final = 'confetti'
    reducido_oculto = ('.p-item',)
    ids = (
        'mainGrid', 'luz-rojo', 'luz-amarillo', 'luz-verde', 'winnerBanner', 'instructionBanner', 'numPart',
        'numPremios', 'btnSpin', 'spinDuration', 'colorDuration', 'configContainer', 'partList', 'pageInfo',
        'prevPage', 'nextPage', 'modal', 'winnerName', 'prizeName', 'prizeIcon', 'btnModalContinue',
    )
    funciones = (
        'init', 'toggleConfig', 'checkValidation', 'getCookie', 'spin', 'autoSelectColor', 'registrarResultado',
        'showWinnerModal', 'closeModal', 'resetUI', 'renderList', 'prevPage', 'nextPage', 'confetti',
        'initAudio', 'playSound', 'alternarSonido',
    )
    endpoints = ('/sorteos/sortear/${sorteoId}/', '/sorteos/registrar-resultados/${sorteoId}/')

    def test_render_list_en_node_pinta_un_item_por_participante_y_pagina(self):
        if not NODE:
            self.skipTest('node no está disponible')
        codigo = (
            "const participantes = [1,2,3,4,5,6].map(n => ({id: n, nombre: n === 1 ? '<b>Ana</b>' : 'P' + n}));\n"
            "let currentPage = 0; const itemsPerPage = 4;\n"
            "const els = {partList: {innerHTML: ''}, pageInfo: {}, prevPage: {}, nextPage: {}};\n"
            "const document = {getElementById: id => els[id]};\n"
            + extraer_funcion(self.script(), 'renderList') +
            "\nrenderList(); console.log(JSON.stringify({html: els.partList.innerHTML, info: els.pageInfo.textContent,"
            " prev: els.prevPage.disabled, next: els.nextPage.disabled}));\n"
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        datos = json.loads(r.stdout)
        self.assertEqual(datos['html'].count('class="p-item"'), 4)
        self.assertEqual(datos['info'], '1/2')
        self.assertEqual((datos['prev'], datos['next']), (True, False))
        self.assertNotIn('<b>Ana</b>', datos['html'])


class RankingShowTests(ComunShow, ShowBase):
    tipo = 'ranking'
    plantilla = 'sorteos/ranking.html'
    funcion_confeti = 'generarConfetti'
    funcion_confeti_final = 'generarConfettiMasivo'
    reducido_oculto = ('.p-item', '.winner-card')
    ids = (
        'mainGrid', 'podioSection', 'card1', 'card2', 'card3', 'nombre1', 'nombre2', 'nombre3', 'monto1',
        'monto2', 'monto3', 'instructionBanner', 'numPart', 'numPremios', 'btnRevelar', 'partList', 'pageInfo',
        'prevPage', 'nextPage', 'modal', 'ganadoresGrid', 'btnModalContinue',
    )
    funciones = (
        'init', 'checkValidation', 'formatPuntos', 'iniciarRevelacion', 'revelarRanking', 'getCookie',
        'asignarPremios', 'cerrarModal', 'renderList', 'prevPage', 'nextPage', 'generarConfetti',
        'generarConfettiMasivo', 'initAudio', 'playSound', 'alternarSonido',
    )
    endpoints = ('/sorteos/registrar-resultados/${sorteoId}/',)

    def test_los_comentarios_corregidos_dicen_inmersion_y_animacion(self):
        fuente = self.fuente()
        self.assertIn('Modo Inmersión', fuente)
        self.assertIn('Animación de Suspenso', fuente)
