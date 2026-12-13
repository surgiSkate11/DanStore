"""Menú lateral de tres estados con grupos en acordeón (T5 · S5, S7, S9, L5 de odd/tasks/lote-2-diseno.md).

Todo se prueba a través del cliente de pruebas (el HTML que recibe cada rol) y leyendo los
archivos estáticos que ese HTML carga. La lógica del navegador (estado, etiquetas, grupos) se prueba
con node si está instalado; si no, esas pruebas se omiten.
"""
import json
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import get_resolver, reverse
from unittest import skipUnless

from clientes.models import Cliente
from dashboard.templatetags.menu_lateral import PAGINAS, SUBPAGINAS, calcular_menu_activo
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from tiendita_project.tests_interfaz import MODULOS, analizar, dar_plan, menu_html

CLAVE = 'Clave-prueba-123'
RAIZ = Path(settings.BASE_DIR)
CSS = RAIZ / 'static' / 'css' / 'styles.css'
JS = RAIZ / 'static' / 'js' / 'interfaz.js'
MODULOS_MENU = MODULOS + ('sorteos', 'catalogos', 'tienda')


def listas_de_grupos(pagina):
    """{id de la lista: atributos} de cada <ul id="grupo-..."> del menú."""
    return {a['id']: a for t, a in pagina.etiquetas if t == 'ul' and (a.get('id') or '').startswith('grupo-')}


def botones_de_grupo(pagina):
    return [a for t, a in pagina.etiquetas if t == 'button' and 'ds-grupo__boton' in (a.get('class') or '')]


def actuales(pagina, valor=None):
    """{href: valor de aria-current} de los enlaces del menú y la barra inferior que lo llevan."""
    return {a['href']: a['aria-current'] for a, _ in pagina.enlaces
            if a.get('aria-current') and (valor is None or a['aria-current'] == valor)}


class BaseMenu(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('menu')
        dar_plan(self.empresa, *MODULOS_MENU)
        self.client.login(username='dueno_menu', password=CLAVE)

    def pagina(self, nombre, *args):
        return analizar(self.client.get(reverse(nombre, args=args)))


class BotonDelMenuTests(BaseMenu):
    def test_la_barra_superior_tiene_el_boton_de_estado_con_aria_controls_y_aria_expanded(self):
        html = self.client.get(reverse('lista_productos')).content.decode()
        cabecera = re.search(r'<header[^>]*class="ds-topbar".*?</header>', html, re.S).group(0)
        boton = re.search(r'<button[^>]*data-ds-menu-modo[^>]*>', cabecera).group(0)
        self.assertIn('aria-controls="ds-menu"', boton)
        self.assertIn('aria-expanded="true"', boton)
        self.assertIn('aria-label="Contraer menú"', boton)
        self.assertIn('id="ds-menu"', html)  # el botón controla algo que existe

    def test_el_boton_del_offcanvas_sigue_ahi_para_577_a_1199_px(self):
        html = self.client.get(reverse('lista_productos')).content.decode()
        cabecera = re.search(r'<header[^>]*class="ds-topbar".*?</header>', html, re.S).group(0)
        self.assertRegex(cabecera, r'data-bs-toggle="offcanvas"[^>]*data-bs-target="#ds-menu"')

    def test_el_boton_del_estado_solo_se_ve_desde_1200_px(self):
        css = CSS.read_text(encoding='utf-8')
        self.assertRegex(css, r'\.ds-menu-toggle, \.ds-menu-modo[^{]*\{\s*display: none;')
        escritorio = re.search(r'@media \(min-width: 1200px\) \{.*?\n\}\n', css, re.S).group(0)
        self.assertRegex(escritorio, r'\.ds-menu-modo \{ display: inline-grid; \}')


class GruposEnAcordeonTests(BaseMenu):
    def test_cada_titulo_de_grupo_es_un_boton_con_aria_expanded_y_aria_controls(self):
        pagina = self.pagina('lista_productos')
        botones = botones_de_grupo(pagina)
        listas = listas_de_grupos(pagina)
        self.assertGreaterEqual(len(botones), 5)
        for boton in botones:
            self.assertEqual(boton.get('type'), 'button')
            self.assertIn(boton.get('aria-expanded'), ('true', 'false'))
            self.assertIn(boton['aria-controls'], listas, boton)

    def test_los_grupos_que_no_son_el_activo_llegan_cerrados_y_con_hidden(self):
        pagina = self.pagina('lista_productos')
        listas = listas_de_grupos(pagina)
        for grupo in ('ventas', 'clientes', 'sorteos', 'catalogos'):
            self.assertIn('hidden', listas[f'grupo-{grupo}'], grupo)
        botones = {b['aria-controls']: b for b in botones_de_grupo(pagina)}
        self.assertEqual(botones['grupo-ventas']['aria-expanded'], 'false')

    def test_el_grupo_de_la_pagina_actual_llega_abierto_y_sin_hidden(self):
        pagina = self.pagina('lista_productos')
        self.assertNotIn('hidden', listas_de_grupos(pagina)['grupo-productos'])
        botones = {b['aria-controls']: b for b in botones_de_grupo(pagina)}
        self.assertEqual(botones['grupo-productos']['aria-expanded'], 'true')

    def test_inicio_y_reportes_no_son_un_acordeon_y_siempre_se_ven(self):
        html = menu_html(self.client.get(reverse('lista_ventas')).content.decode())
        fijo = re.search(r'<li class="ds-grupo ds-grupo--fijo".*?</ul>\s*</li>', html, re.S).group(0)
        self.assertNotRegex(fijo, r'\shidden[\s>]')
        self.assertNotIn('<button', fijo)
        self.assertIn('Inicio', fijo)
        self.assertIn('Reportes', fijo)

    def test_los_enlaces_de_los_grupos_cerrados_no_se_pueden_enfocar(self):
        # Una lista con hidden no es enfocable: el CSS no la puede mostrar con display distinto de none.
        css = CSS.read_text(encoding='utf-8')
        self.assertRegex(css, r'\.ds-sidebar \[hidden\] \{ display: none !important; \}')


class ModuloActivoTests(BaseMenu):
    def test_en_una_pagina_del_menu_la_opcion_lleva_aria_current_page(self):
        pagina = self.pagina('lista_productos')
        self.assertEqual(actuales(pagina).get(reverse('lista_productos')), 'page')
        self.assertNotIn('true', actuales(pagina).values())
        self.assertNotIn(reverse('lista_ventas'), actuales(pagina))

    def test_en_una_subpagina_la_opcion_padre_lleva_aria_current_true_y_su_grupo_esta_abierto(self):
        producto = Producto.objects.create(empresa=self.empresa, nombre='Pan', categoria='Panes',
                                           precio=Decimal('0.50'), stock=5, estado='disponible')
        pagina = self.pagina('editar_producto', producto.pk)
        self.assertEqual(actuales(pagina).get(reverse('lista_productos')), 'true')
        self.assertNotIn('page', [v for h, v in actuales(pagina).items()
                                  if h != reverse('lista_productos') or v != 'true'])
        self.assertNotIn('hidden', listas_de_grupos(pagina)['grupo-productos'])
        self.assertIn('hidden', listas_de_grupos(pagina)['grupo-ventas'])

    def test_detalle_de_cliente_marca_clientes_y_abre_su_grupo(self):
        cliente = Cliente.objects.create(nombre='Lucia', ruc_cedula='1111111111')
        cliente.empresas.add(self.empresa)
        pagina = self.pagina('detalle_cliente', cliente.pk)
        self.assertEqual(actuales(pagina).get(reverse('lista_clientes')), 'true')
        self.assertNotIn('hidden', listas_de_grupos(pagina)['grupo-clientes'])
        self.assertIn('hidden', listas_de_grupos(pagina)['grupo-productos'])

    def test_deudas_esta_en_el_grupo_ventas_y_se_marca_como_pagina_actual(self):
        pagina = self.pagina('lista_deudas')
        self.assertEqual(actuales(pagina).get(reverse('lista_deudas')), 'page')
        self.assertNotIn('hidden', listas_de_grupos(pagina)['grupo-ventas'])
        html = menu_html(self.client.get(reverse('lista_ventas')).content.decode())
        grupo = re.search(r'<ul class="ds-lista" id="grupo-ventas".*?</ul>', html, re.S).group(0)
        self.assertIn(reverse('lista_deudas'), grupo)
        self.assertIn('Deudas por cobrar', grupo)

    def test_la_barra_inferior_marca_la_subpagina_con_aria_current_true(self):
        producto = Producto.objects.create(empresa=self.empresa, nombre='Pan', categoria='Panes',
                                           precio=Decimal('0.50'), stock=5, estado='disponible')
        html = self.client.get(reverse('editar_producto', args=[producto.pk])).content.decode()
        barra = re.search(r'<nav[^>]*id="ds-tabbar".*?</nav>', html, re.S).group(0)
        self.assertRegex(barra, r'<a class="ds-tab" href="%s" aria-current="true"' % re.escape(reverse('lista_productos')))
        barra = re.search(r'<nav[^>]*id="ds-tabbar".*?</nav>',
                          self.client.get(reverse('lista_productos')).content.decode(), re.S).group(0)
        self.assertRegex(barra, r'href="%s" aria-current="page"' % re.escape(reverse('lista_productos')))

    def test_el_superadmin_tambien_ve_su_grupo_abierto_y_la_pagina_marcada(self):
        User.objects.create_superuser('admin_menu', 'a@example.com', CLAVE)
        self.client.logout()
        self.client.login(username='admin_menu', password=CLAVE)
        pagina = self.pagina('saas_control_panel')
        self.assertEqual(actuales(pagina).get(reverse('saas_control_panel')), 'page')
        self.assertNotIn('hidden', listas_de_grupos(pagina)['grupo-saas'])


class MapaDeUrlsTests(SimpleTestCase):
    """El mapa vive en un template tag porque settings.py no se toca (L5)."""

    def test_las_subpaginas_del_diagnostico_resaltan_su_opcion_padre(self):
        esperado = {
            'editar_producto': ('productos', 'lista_productos'),
            'detalle_venta': ('ventas', 'lista_ventas'),
            'editar_venta': ('ventas', 'lista_ventas'),
            'detalle_cliente': ('clientes', 'lista_clientes'),
            'editar_cliente': ('clientes', 'lista_clientes'),
            'detalle_sorteo': ('sorteos', 'lista_sorteos'),
            'gestionar_premios': ('sorteos', 'lista_sorteos'),
            'gestionar_participantes': ('sorteos', 'lista_sorteos'),
            'saas_listar_registros': ('saas', 'saas_control_panel'),
            'saas_crear_registro': ('saas', 'saas_control_panel'),
            'top_clientes': ('general', 'tenant_reportes'),
        }
        for nombre, (grupo, opcion) in esperado.items():
            self.assertEqual(calcular_menu_activo(nombre),
                             {'grupo': grupo, 'opcion': opcion, 'exacta': False}, nombre)

    def test_una_pagina_exacta_se_marca_como_exacta_y_dashboard_tenant_es_inicio(self):
        self.assertEqual(calcular_menu_activo('lista_deudas'),
                         {'grupo': 'ventas', 'opcion': 'lista_deudas', 'exacta': True})
        self.assertEqual(calcular_menu_activo('dashboard_tenant'),
                         {'grupo': 'general', 'opcion': 'dashboard_router', 'exacta': True})

    def test_una_pagina_fuera_del_menu_no_marca_nada(self):
        for nombre in ('perfil', '', None, 'no_existe'):
            self.assertEqual(calcular_menu_activo(nombre or ''), {'grupo': '', 'opcion': '', 'exacta': False})

    def test_los_nombres_del_mapa_son_urls_reales(self):
        existentes = {nombre for nombre in get_resolver().reverse_dict.keys() if isinstance(nombre, str)}
        for nombre in list(PAGINAS) + list(SUBPAGINAS):
            if nombre == 'top_clientes':  # no es una URL: es un dato de la pantalla de reportes
                continue
            self.assertIn(nombre, existentes, nombre)


class EstadosDelMenuTests(BaseMenu):
    def test_el_script_del_head_lee_ds_menu_y_pone_data_menu_antes_de_pintar(self):
        html = self.client.get(reverse('lista_productos')).content.decode()
        cabeza = html.split('</head>')[0]
        guion = re.search(r'<script>[^<]*localStorage\.getItem\(\'ds\.menu\'\)[^<]*</script>', cabeza)
        self.assertIsNotNone(guion, 'falta el script de <head> que lee ds.menu')
        self.assertIn("setAttribute('data-menu'", guion.group(0))
        self.assertIn('try {', guion.group(0))
        self.assertIn('catch (e)', guion.group(0))
        # va antes de la hoja de estilos para no parpadear
        self.assertLess(cabeza.index("getItem('ds.menu')"), cabeza.index('css/styles.css'))

    def test_el_css_define_los_tres_anchos_solo_desde_1200_px(self):
        css = CSS.read_text(encoding='utf-8')
        escritorio = re.search(r'@media \(min-width: 1200px\) \{.*?\n\}\n', css, re.S).group(0)
        self.assertIn('grid-template-columns: 248px minmax(0, 1fr)', escritorio)
        self.assertIn('html[data-menu="iconos"] .ds-shell { grid-template-columns: 72px minmax(0, 1fr); }', escritorio)
        self.assertIn('html[data-menu="oculto"] .ds-shell { grid-template-columns: 0 minmax(0, 1fr); }', escritorio)
        # el estado guardado no se usa fuera de esa media query (577-1199 px sigue el offcanvas)
        resto = css.replace(escritorio, '')
        self.assertNotIn('data-menu="iconos"] .ds-shell', resto)

    def test_en_modo_iconos_el_texto_queda_oculto_a_la_vista_pero_no_al_lector(self):
        css = CSS.read_text(encoding='utf-8')
        self.assertRegex(css, r'html\[data-menu="iconos"\] #ds-menu \.ds-link > span \{[^}]*clip: rect\(0, 0, 0, 0\)')
        self.assertNotRegex(css, r'html\[data-menu="iconos"\] #ds-menu \.ds-link > span \{[^}]*display: none')

    def test_el_menu_oculto_sale_del_orden_de_tabulacion(self):
        css = CSS.read_text(encoding='utf-8')
        self.assertRegex(css, r'html\[data-menu="oculto"\] #ds-menu\.ds-sidebar \{[^}]*visibility: hidden')

    def test_las_transiciones_nuevas_quedan_anuladas_con_prefers_reduced_motion(self):
        css = CSS.read_text(encoding='utf-8')
        self.assertIn('transition: grid-template-columns 200ms', css)
        self.assertIn('transition: grid-template-rows 200ms', css)
        bloques = re.findall(r'@media \(prefers-reduced-motion: reduce\) \{(.*?)\n\}', css, re.S)
        especifico = [b for b in bloques if '.ds-shell' in b][0]
        self.assertRegex(especifico, r'\.ds-shell, \.ds-grupo__cuerpo, \.ds-grupo__flecha \{ transition: none; \}')
        self.assertRegex(especifico, r'#ds-menu\.ds-sidebar[^{]*\{ transition: none !important; \}')

    def test_el_js_guarda_el_estado_en_las_claves_del_diseno(self):
        js = JS.read_text(encoding='utf-8')
        self.assertIn("'ds.menu'", js)
        self.assertIn("'ds.menu.grupos'", js)
        self.assertIn('prefers-reduced-motion', js)


class TextosYSobrantesDelMenuTests(BaseMenu):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(reverse('lista_productos')).content.decode()
        self.menu = menu_html(self.html)

    def test_el_menu_usa_los_nombres_de_la_seccion_5(self):
        for texto in ('>Productos<', '>Nuevo producto<', '>Importar Excel/CSV<', '>Clientes<', '>Nuevo cliente<',
                      '>Ventas<', '>Nueva venta<', '>Datos de la factura<', '>Deudas por cobrar<',
                      '>Sorteos<', '>Nuevo sorteo<', '>Tienda en línea<'):
            self.assertIn(texto, self.menu, texto)
        for viejo in ('Ver Todos', 'Agregar Producto', 'Ver Clientes', 'Crear Cliente', 'Ventas/Facturas',
                      'Ver Facturas', 'Crear Factura', 'Ver Sorteos', 'Nuevo Sorteo', 'Editor visual',
                      'Iniciar sesión para continuar'):
            self.assertNotIn(viejo, self.menu, viejo)

    def test_los_titulos_de_grupo_ya_no_llevan_un_icono_propio(self):
        for boton in re.findall(r'<button[^>]*ds-grupo__boton.*?</button>', self.menu, re.S):
            self.assertEqual(re.findall(r'<i class="([^"]+)"', boton), ['bi bi-chevron-down ds-grupo__flecha'])

    def test_el_superadmin_ve_los_nombres_cortos(self):
        User.objects.create_superuser('admin_menu2', 'a@example.com', CLAVE)
        self.client.logout()
        self.client.login(username='admin_menu2', password=CLAVE)
        menu = menu_html(self.client.get(reverse('perfil')).content.decode())
        for texto in ('>Panel<', '>Empresas<', '>Base de datos<', '>Configuración<'):
            self.assertIn(texto, menu, texto)
        for viejo in ('Panel Global', 'Empresas Clientes', 'Base de Datos', 'Ajustes'):
            self.assertNotIn(viejo, menu, viejo)

    def test_la_barra_superior_ya_no_tiene_la_campana_de_avisos_ni_el_pie(self):
        self.assertNotIn('ds-avisos', self.html)
        self.assertNotIn('Por ahora no hay avisos nuevos', self.html)
        self.assertNotIn('Sistema de Gestión de Inventario', self.html)
        self.assertNotIn('<footer', self.html)

    def test_el_menu_de_usuario_es_texto_plano_y_dice_ayuda_y_soporte(self):
        cabecera = re.search(r'<header[^>]*class="ds-topbar".*?</header>', self.html, re.S).group(0)
        self.assertIn('Ayuda y soporte', cabecera)
        self.assertNotIn('Soporte Técnico', cabecera)
        self.assertNotIn('dropdown-header-premium', cabecera)
        self.assertNotIn('ACTIVA', cabecera)

    def test_el_estado_de_la_cuenta_solo_se_muestra_si_esta_suspendida(self):
        self.assertNotIn('Cuenta suspendida', self.html)

    def test_cerrar_sesion_sigue_siendo_un_formulario_post(self):
        self.assertIn(f'<form method="post" action="{reverse("logout")}"', self.html)
        self.assertIn('Cerrar sesión', self.html)

    def test_sincronizar_sheets_exige_el_permiso_de_crear_como_las_opciones_vecinas(self):
        # El dueño lo ve; el detalle de permisos lo cubre tiendita_project.tests_interfaz.
        self.assertIn(reverse('sincronizar_sheets'), self.menu)


NODE = shutil.which('node')
GUION_NODE = r"""
const fs = require('fs'), vm = require('vm');
const sandbox = { console };
sandbox.window = sandbox;
sandbox.document = { readyState: 'loading', addEventListener() {}, documentElement: { style: { setProperty() {} } } };
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
const m = sandbox.window.interfazMenu;
const almacen = (datos) => ({ getItem: (k) => (k in datos ? datos[k] : null) });
const roto = { getItem() { throw new Error('bloqueado'); } };
console.log(JSON.stringify({
  ciclo: ['abierto', 'iconos', 'oculto'].map(m.siguienteModo),
  invalido: [m.siguienteModo('x'), m.siguienteModo(null), m.normalizarModo('otro')],
  etiquetas: m.MODOS.map(m.etiquetaModo),
  guardado: [m.leerModo(almacen({ 'ds.menu': 'iconos' })), m.leerModo(almacen({ 'ds.menu': 'oculto' })),
             m.leerModo(almacen({ 'ds.menu': 'raro' })), m.leerModo(almacen({})), m.leerModo(roto)],
  grupos: [m.leerGrupos(almacen({ 'ds.menu.grupos': '{"ventas":true}' })), m.leerGrupos(almacen({ 'ds.menu.grupos': '{rota' })),
           m.leerGrupos(almacen({ 'ds.menu.grupos': '[1]' })), m.leerGrupos(roto)],
  abierto: [m.grupoAbierto(false, undefined, false), m.grupoAbierto(true, false, false), m.grupoAbierto(false, true, false),
            m.grupoAbierto(false, false, true), m.grupoAbierto(false, false, false)],
}));
"""


@skipUnless(NODE, 'node no está instalado: se omite la prueba de la lógica del navegador')
class LogicaDelNavegadorTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        resultado = subprocess.run([NODE, '-e', GUION_NODE, str(JS)], capture_output=True, text=True, encoding='utf-8', timeout=60)
        if resultado.returncode != 0:
            raise AssertionError(resultado.stderr)
        cls.salida = json.loads(resultado.stdout)

    def test_el_boton_recorre_abierto_iconos_oculto_y_vuelve(self):
        self.assertEqual(self.salida['ciclo'], ['iconos', 'oculto', 'abierto'])

    def test_un_valor_desconocido_se_trata_como_abierto(self):
        self.assertEqual(self.salida['invalido'], ['iconos', 'iconos', 'abierto'])

    def test_la_etiqueta_cambia_segun_el_estado(self):
        self.assertEqual(self.salida['etiquetas'], ['Contraer menú', 'Ocultar menú', 'Mostrar menú'])

    def test_leer_el_estado_guardado_y_tolerar_que_localstorage_falle(self):
        self.assertEqual(self.salida['guardado'], ['iconos', 'oculto', 'abierto', 'abierto', 'abierto'])

    def test_los_grupos_guardados_toleran_datos_rotos(self):
        self.assertEqual(self.salida['grupos'], [{'ventas': True}, {}, {}, {}])

    def test_un_grupo_se_abre_si_es_el_activo_si_esta_guardado_o_mientras_se_filtra(self):
        self.assertEqual(self.salida['abierto'], [False, True, True, True, False])
