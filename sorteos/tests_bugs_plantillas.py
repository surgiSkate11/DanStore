"""Pruebas de los bugs de las plantillas ranking.html y cofre.html (lote 2).

Se verifica la página renderizada con el cliente de pruebas. Si hay `node`, el JS de las
funciones afectadas se ejecuta de verdad; las comprobaciones estructurales corren siempre.
"""
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.template.loader import get_template
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from sorteos.testing import dar_consentimiento_de_sorteos
from sorteos.models import Premio, Sorteo, SorteoPremio

NODE = shutil.which('node')
BOM = b'\xef\xbb\xbf'


def extraer_funcion(js, nombre):
    """Texto completo de `function nombre(...) { ... }` (o `async function`), con llaves balanceadas."""
    m = re.search(r'(?:async\s+)?function\s+%s\s*\(' % re.escape(nombre), js)
    if not m:
        return None
    i = js.index('{', m.end())
    nivel = 0
    for j in range(i, len(js)):
        if js[j] == '{':
            nivel += 1
        elif js[j] == '}':
            nivel -= 1
            if nivel == 0:
                return js[m.start():j + 1]
    return None


def ejecutar_node(codigo):
    with tempfile.TemporaryDirectory() as tmp:
        ruta = Path(tmp) / 'prueba.js'
        ruta.write_text(codigo, encoding='utf-8')
        return subprocess.run([NODE, str(ruta)], capture_output=True, text=True, timeout=30, encoding='utf-8')


class PlantillasSorteoBase(TestCase):
    tipo = None
    cantidad_premios = 3

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('tienda-sorteos')
        for n in range(6):
            c = Cliente.objects.create(nombre=f'Cliente {n}', ruc_cedula=f'17000000{n:02d}')
            c.empresas.add(self.empresa)
            dar_consentimiento_de_sorteos(c, self.empresa)
        self.sorteo = Sorteo.objects.create(
            empresa=self.empresa, nombre='Sorteo de prueba', tipo=self.tipo, criterio='todos',
        )
        for n in range(self.cantidad_premios):
            premio = Premio.objects.create(empresa=self.empresa, nombre=f'Premio {n}', tipo='producto_gratis')
            SorteoPremio.objects.create(sorteo=self.sorteo, premio=premio, orden=n, numero_cofre=n + 1)
        self.client.force_login(self.dueno)

    def pagina(self):
        resp = self.client.get(reverse('ejecutar_sorteo', args=[self.sorteo.pk]))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode('utf-8')

    def script(self):
        bloques = re.findall(r'<script>(.*?)</script>', self.pagina(), re.S)
        self.assertTrue(bloques, 'la página no tiene <script> en línea')
        return max(bloques, key=len)

    def bytes_plantilla(self, nombre):
        return Path(get_template(nombre).origin.name).read_bytes()


class RankingPlantillaTests(PlantillasSorteoBase):
    tipo = 'ranking'

    def test_la_plantilla_no_empieza_con_bom(self):
        datos = self.bytes_plantilla('sorteos/ranking.html')
        self.assertFalse(datos.startswith(BOM), f'empieza con {datos[:6]!r}')
        self.assertNotIn(BOM, datos)

    def test_la_pagina_renderizada_no_empieza_con_bom(self):
        self.assertFalse(self.pagina().lstrip(' \r\n').startswith('\ufeff'))

    def test_render_list_pinta_el_emoji_una_sola_vez(self):
        cuerpo = extraer_funcion(self.script(), 'renderList')
        self.assertIsNotNone(cuerpo)
        self.assertEqual(cuerpo.count('${emoji}'), 1)

    def test_cols_se_declara_antes_de_generar_confetti(self):
        js = self.script()
        decl = re.search(r'\b(?:const|let|var)\s+cols\b', js)
        self.assertIsNotNone(decl, 'cols no está declarada')
        self.assertLess(decl.start(), js.index('function generarConfetti('))

    def test_el_script_pasa_la_sintaxis_de_node(self):
        if not NODE:
            self.skipTest('node no está disponible')
        # El script usa variables de plantilla ya renderizadas: se comprueba solo la sintaxis.
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / 'ranking.js'
            ruta.write_text(self.script(), encoding='utf-8')
            r = subprocess.run([NODE, '--check', str(ruta)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_render_list_en_node_emite_un_emoji_por_participante(self):
        if not NODE:
            self.skipTest('node no está disponible')
        js = self.script()
        codigo = (
            "const participantes = [1,2,3,4].map(n => ({nombre:'P'+n, puntos:n*10}));\n"
            "let currentPage = 0; const itemsPerPage = 4;\n"
            "const els = {partList:{innerHTML:''}, pageInfo:{}, prevPage:{}, nextPage:{}};\n"
            "const document = {getElementById: id => els[id]};\n"
            + extraer_funcion(js, 'renderList') +
            "\nrenderList(); console.log(JSON.stringify(els.partList.innerHTML));\n"
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        html = json.loads(r.stdout)
        self.assertEqual(len(re.findall('🥇', html)), 1)
        self.assertEqual(len(re.findall('🥈', html)), 1)
        self.assertEqual(len(re.findall('🥉', html)), 1)
        self.assertEqual(len(re.findall('👤', html)), 1)

    def test_generar_confetti_en_node_usa_la_paleta_sin_errores(self):
        if not NODE:
            self.skipTest('node no está disponible')
        js = self.script()
        inicio = min(js.index('function generarConfetti('), re.search(r'\bconst\s+cols\b', js).start())
        fin_fn = extraer_funcion(js, 'generarConfettiMasivo')
        fin = js.index(fin_fn) + len(fin_fn)
        codigo = (
            "const creados = [];\n"
            "const document = {createElement: () => { const e = {style:{}, remove(){}}; creados.push(e); return e; },"
            " body:{appendChild(){}}};\n"
            "const setTimeout = fn => fn();\n"
            + js[inicio:fin] +
            "\ngenerarConfetti();\n"
            "console.log(JSON.stringify({n: creados.length, fondos: [...new Set(creados.map(e => e.style.background))]}));\n"
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        datos = json.loads(r.stdout)
        self.assertEqual(datos['n'], 100)
        self.assertTrue(all(re.fullmatch(r'#[0-9a-f]{6}', f) for f in datos['fondos']), datos['fondos'])


class CofrePlantillaTests(PlantillasSorteoBase):
    tipo = 'cofre'

    def test_el_catch_no_llama_a_funciones_inexistentes(self):
        js = self.script()
        funciones = set(re.findall(r'function\s+(\w+)\s*\(', js))
        cuerpo = extraer_funcion(js, 'registrarResultado')
        catch = cuerpo[cuerpo.rindex('.catch'):]
        llamadas = set(re.findall(r'(?<![\w.])(\w+)\s*\(', catch)) - {'catch', 'if'}
        desconocidas = llamadas - funciones - {'showToast'}
        self.assertEqual(desconocidas, set())

    def test_no_queda_ninguna_llamada_a_reset_ui(self):
        js = self.script()
        if 'function resetUI' not in js:
            self.assertNotIn('resetUI(', js)

    def test_el_catch_avisa_en_espanol(self):
        cuerpo = extraer_funcion(self.script(), 'registrarResultado')
        catch = cuerpo[cuerpo.rindex('.catch'):]
        self.assertRegex(catch, r"showToast\('[^']*(No se pudo|Error)[^']*'")

    def test_registrar_resultado_sin_red_se_recupera_en_node(self):
        if not NODE:
            self.skipTest('node no está disponible')
        js = self.script()
        codigo = (
            "const sorteoId = 1; let ganadorActual = {id: 1}; let premioActual = {id: 2};\n"
            "let premiosDisponibles = []; let intentosPremioActual = 2;\n"
            "const toasts = []; function showToast(m, t) { toasts.push([m, t]); }\n"
            "let rendered = 0; function renderCofres() { rendered++; }\n"
            "function getCookie() { return 'tok'; }\n"
            "const leerRespuestaJSON = r => r.json();  // global de base.html (lector común, Lote 1)\n"
            "class FormData { append() {} }\n"
            "const fetch = () => Promise.reject(new Error('sin red'));\n"
            "let btnSpin = {disabled: true, innerHTML: ''};\n"
            "const els = {mainGrid: {classList: {remove(){}}}, winnerBanner: {style: {}}};\n"
            "const document = {getElementById: id => els[id]};\n"
            + extraer_funcion(js, 'resetRound') + "\n"
            + extraer_funcion(js, 'registrarResultado') + "\n"
            "registrarResultado({classList: {remove(){}}});\n"
            "setTimeout(() => console.log(JSON.stringify({toasts, rendered, deshabilitado: btnSpin.disabled})), 50);\n"
        )
        r = ejecutar_node(codigo)
        self.assertEqual(r.returncode, 0, r.stderr)
        datos = json.loads(r.stdout)
        self.assertEqual(len(datos['toasts']), 1)
        self.assertEqual(datos['toasts'][0][1], 'error')
        self.assertRegex(datos['toasts'][0][0], r'No se pudo')
        self.assertEqual(datos['rendered'], 1)
        self.assertFalse(datos['deshabilitado'])
