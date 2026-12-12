"""Estructura general de la interfaz (5.1.0, S2-S7): menú lateral, barra superior, barra inferior en celular y color de marca.

Todo se prueba a través del cliente de pruebas: lo que cada rol ve en el HTML de la página.
"""
import re
from html.parser import HTMLParser

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.models import Empresa, Plan
from empresas.testing import crear_empresa_con_dueno
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

CLAVE = 'Clave-prueba-123'


class _Etiquetas(HTMLParser):
    """Junta los <a> y las etiquetas de la página con sus atributos y su texto."""

    def __init__(self):
        super().__init__()
        self.enlaces = []      # [(atributos, texto)]
        self.etiquetas = []    # [(nombre, atributos)]
        self.estilos = []      # contenido de cada <style>
        self._abierto = None
        self._en_style = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.etiquetas.append((tag, attrs))
        if tag == 'a':
            self._abierto = [attrs, '']
            self.enlaces.append(self._abierto)
        if tag == 'style':
            self._en_style = True
            self.estilos.append('')

    def handle_endtag(self, tag):
        if tag == 'a':
            self._abierto = None
        if tag == 'style':
            self._en_style = False

    def handle_data(self, data):
        if self._abierto is not None:
            self._abierto[1] += data
        if self._en_style:
            self.estilos[-1] += data


def analizar(response):
    parser = _Etiquetas()
    parser.feed(response.content.decode())
    return parser


def hrefs(parser):
    return {a.get('href') for a, _ in parser.enlaces}


def con_href(parser, href):
    return [a for a, _ in parser.enlaces if a.get('href') == href]


def menu_html(html):
    """El HTML del menú lateral (<aside id="ds-menu">), sin el contenido de la página."""
    return re.search(r'<aside[^>]*id="ds-menu".*?</aside>', html, re.S).group(0)


def crear_modulos(*codigos):
    return [ModuloSaaS.objects.get_or_create(codigo=c, defaults={'nombre': c.title()})[0] for c in codigos]


def dar_plan(empresa, *codigos):
    plan = Plan.objects.create(nombre='Plan de prueba')
    plan.modulos.set(crear_modulos(*codigos))
    suscripcion = empresa.suscripcion
    suscripcion.plan = plan
    suscripcion.save()


MODULOS = ('productos', 'ventas', 'clientes', 'reportes')


class MenuLateralDelDuenoTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('boutique')
        dar_plan(self.empresa, *MODULOS)
        self.client.login(username='dueno_boutique', password=CLAVE)

    def test_el_dueno_ve_el_menu_lateral_con_los_enlaces_de_sus_modulos(self):
        pagina = analizar(self.client.get(reverse('lista_productos')))
        lateral = [a for t, a in pagina.etiquetas if t == 'aside' and a.get('id') == 'ds-menu']
        self.assertEqual(len(lateral), 1)
        enlaces = hrefs(pagina)
        for nombre in ('lista_productos', 'crear_producto', 'lista_ventas', 'crear_venta',
                       'panel_pedidos', 'lista_clientes', 'tenant_reportes', 'dashboard_router'):
            self.assertIn(reverse(nombre), enlaces, nombre)

    def test_el_enlace_de_la_pagina_actual_lleva_aria_current_y_los_demas_no(self):
        pagina = analizar(self.client.get(reverse('lista_productos')))
        actuales = [a.get('href') for a, _ in pagina.enlaces if a.get('aria-current') == 'page']
        self.assertIn(reverse('lista_productos'), actuales)
        self.assertNotIn(reverse('lista_ventas'), actuales)
        self.assertNotIn(reverse('lista_clientes'), actuales)

    def test_no_hay_menu_de_superadmin_para_el_dueno(self):
        pagina = analizar(self.client.get(reverse('lista_productos')))
        enlaces = hrefs(pagina)
        for nombre in ('dashboard_saas', 'saas_empresas', 'saas_pagos', 'saas_control_panel', 'saas_tickets'):
            self.assertNotIn(reverse(nombre), enlaces, nombre)

    def test_el_dueno_con_permiso_de_crear_ve_agregar_producto_en_el_menu(self):
        menu = menu_html(self.client.get(reverse('lista_productos')).content.decode())
        for nombre in ('crear_producto', 'importar_excel', 'sincronizar_sheets', 'crear_cliente', 'configuracion_facturas'):
            self.assertIn(reverse(nombre), menu, nombre)

    def test_se_conserva_el_menu_de_usuario_del_dueno(self):
        # PRESERVE: lo que ya existía en el menú de usuario sigue ahí.
        pagina = analizar(self.client.get(reverse('lista_productos')))
        enlaces = hrefs(pagina)
        for nombre in ('perfil', 'lista_roles', 'lista_empleados'):
            self.assertIn(reverse(nombre), enlaces, nombre)
        html = self.client.get(reverse('lista_productos')).content.decode()
        self.assertIn('id="supportModal"', html)
        # Cerrar sesión es un formulario POST (Django 5 no acepta GET en logout).
        self.assertIn(f'<form method="post" action="{reverse("logout")}"', html)
        self.assertIn('Cerrar sesión', html)


class MenuDeSuperadminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin_saas', 'a@example.com', CLAVE)
        self.client.login(username='admin_saas', password=CLAVE)

    def test_el_superadmin_ve_el_grupo_saas_y_no_el_menu_de_tienda(self):
        pagina = analizar(self.client.get(reverse('perfil')))
        enlaces = hrefs(pagina)
        for nombre in ('dashboard_saas', 'saas_empresas', 'saas_tickets', 'saas_pagos',
                       'saas_control_panel', 'saas_configuracion', 'saas_equipo'):
            self.assertIn(reverse(nombre), enlaces, nombre)
        for nombre in ('lista_productos', 'crear_venta', 'lista_clientes'):
            self.assertNotIn(reverse(nombre), enlaces, nombre)

    def test_el_superadmin_usa_el_color_de_respaldo(self):
        html = self.client.get(reverse('perfil')).content.decode()
        self.assertRegex(html, r'data-brand-color="#4338CA"')


class MenuDelEmpleadoTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('tienda-e')
        dar_plan(self.empresa, *MODULOS)
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Bodeguero')
        cargo.modulos_permitidos.set(crear_modulos('productos'))
        cargo.permisos_detallados = {'productos': ['ver']}
        cargo.save()
        self.empleado = User.objects.create_user('emp_bodega', password=CLAVE)
        UserProfile.objects.update_or_create(
            user=self.empleado, defaults={'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo})
        self.client.login(username='emp_bodega', password=CLAVE)

    def test_el_empleado_sin_modulo_no_ve_su_enlace(self):
        pagina = analizar(self.client.get(reverse('lista_productos')))
        enlaces = hrefs(pagina)
        self.assertIn(reverse('lista_productos'), enlaces)
        for nombre in ('lista_ventas', 'crear_venta', 'panel_pedidos', 'lista_clientes', 'tenant_reportes'):
            self.assertNotIn(reverse(nombre), enlaces, nombre)

    def test_el_empleado_sin_permiso_de_crear_no_ve_agregar_producto_en_el_menu(self):
        # La propia página de productos puede ofrecer sus botones: aquí solo se mira el menú.
        menu = menu_html(self.client.get(reverse('lista_productos')).content.decode())
        self.assertIn(reverse('lista_productos'), menu)
        self.assertNotIn(reverse('crear_producto'), menu)
        self.assertNotIn(reverse('importar_excel'), menu)

    def test_el_empleado_no_ve_las_opciones_del_dueno(self):
        enlaces = hrefs(analizar(self.client.get(reverse('lista_productos'))))
        self.assertNotIn(reverse('lista_roles'), enlaces)
        self.assertNotIn(reverse('lista_empleados'), enlaces)

    def test_la_barra_inferior_solo_muestra_lo_que_el_empleado_puede_usar(self):
        pagina = analizar(self.client.get(reverse('lista_productos')))
        barra = [a for t, a in pagina.etiquetas if t == 'nav' and a.get('id') == 'ds-tabbar']
        self.assertEqual(len(barra), 1)
        html = self.client.get(reverse('lista_productos')).content.decode()
        barra_html = re.search(r'<nav[^>]*id="ds-tabbar".*?</nav>', html, re.S).group(0)
        self.assertIn(reverse('lista_productos'), barra_html)
        self.assertNotIn(reverse('crear_venta'), barra_html)
        self.assertNotIn(reverse('panel_pedidos'), barra_html)


class ColorDeMarcaTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('marca')
        dar_plan(self.empresa, *MODULOS)
        self.client.login(username='dueno_marca', password=CLAVE)

    def fijar_color(self, valor):
        # update() evita las validaciones del modelo: así se prueba un valor hostil ya guardado.
        Empresa.objects.filter(pk=self.empresa.pk).update(color_primario=valor)

    def test_el_color_de_la_empresa_llega_solo_en_un_atributo_de_datos(self):
        self.fijar_color('#9F1239')
        respuesta = self.client.get(reverse('lista_productos'))
        html = respuesta.content.decode()
        self.assertEqual(html.count('data-brand-color="#9F1239"'), 1)
        # En ningún <style> ni atributo style aparece el color de la empresa.
        pagina = analizar(respuesta)
        self.assertFalse(any('9F1239' in css.upper() for css in pagina.estilos))
        for _, attrs in pagina.etiquetas:
            self.assertNotIn('9F1239', (attrs.get('style') or '').upper())

    def test_un_color_malicioso_no_se_imprime_en_ningun_estilo(self):
        for hostil in ('red;}x', '"><i>'):
            with self.subTest(valor=hostil):
                self.fijar_color(hostil)
                respuesta = self.client.get(reverse('lista_productos'))
                html = respuesta.content.decode()
                self.assertNotIn('"><i>', html)
                pagina = analizar(respuesta)
                self.assertFalse(any(hostil in css for css in pagina.estilos))
                for _, attrs in pagina.etiquetas:
                    self.assertNotIn(hostil, attrs.get('style') or '')
                # Solo puede aparecer (escapado) dentro del atributo de datos.
                sin_atributo = re.sub(r'data-brand-color="[^"]*"', '', html)
                self.assertNotIn('red;}x', sin_atributo)

    def test_sin_empresa_se_usa_el_respaldo(self):
        self.client.logout()
        html = self.client.get(reverse('login')).content.decode()
        self.assertNotIn('9F1239', html.upper())


class EstructuraYAccesibilidadTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('estructura')
        dar_plan(self.empresa, *MODULOS)
        self.client.login(username='dueno_estructura', password=CLAVE)
        self.html = self.client.get(reverse('lista_productos')).content.decode()
        self.pagina = analizar(self.client.get(reverse('lista_productos')))

    def test_hay_enlace_para_saltar_al_contenido_y_su_destino(self):
        saltos = [a for a, texto in self.pagina.enlaces if 'Saltar al contenido' in texto]
        self.assertEqual(len(saltos), 1)
        destino = saltos[0]['href'].lstrip('#')
        ids = [a.get('id') for _, a in self.pagina.etiquetas]
        self.assertEqual(ids.count(destino), 1)

    def test_hay_barra_inferior_con_los_cinco_accesos(self):
        barra = re.search(r'<nav[^>]*id="ds-tabbar".*?</nav>', self.html, re.S).group(0)
        for texto in ('Inicio', 'Vender', 'Pedidos', 'Productos', 'Más'):
            self.assertIn(texto, barra)
        # «Más» abre el menú completo (Bootstrap offcanvas).
        self.assertRegex(barra, r'data-bs-toggle="offcanvas"[^>]*data-bs-target="#ds-menu"'
                                r'|data-bs-target="#ds-menu"[^>]*data-bs-toggle="offcanvas"')

    def test_hay_buscador_de_menu_y_menu_de_usuario_en_la_barra_superior(self):
        self.assertIn('id="ds-buscar"', self.html)
        self.assertIn('id="ds-usuario"', self.html)
        # El buscador dice que filtra el menú (no es un buscador global).
        self.assertIn('placeholder="Buscar en el menú"', self.html)
        # En 577-1199 px el menú se abre con un botón de la barra superior.
        cabecera = re.search(r'<header[^>]*class="ds-topbar".*?</header>', self.html, re.S).group(0)
        self.assertRegex(cabecera, r'data-bs-toggle="offcanvas"[^>]*data-bs-target="#ds-menu"')

    def test_carga_el_js_de_la_interfaz_y_el_cuerpo_lleva_el_color_en_un_atributo(self):
        self.assertRegex(self.html, r'<script src="[^"]*js/interfaz\.js[^"]*"')
        self.assertRegex(self.html, r'<body data-brand-color="#[0-9A-Fa-f]{6}">')

    def test_el_menu_activo_y_el_contenido_siguen_existiendo(self):
        # PRESERVE: bloques y funciones globales de la página base.
        for texto in ('function showDjangoToast', 'function compartirDocumento',
                      'function showConfirmationModal', 'function showToast', 'id="confirmationModal"'):
            self.assertIn(texto, self.html)


class PaginasSinSesionTests(TestCase):
    def test_la_pantalla_de_inicio_de_sesion_no_lleva_menu_ni_barra_inferior(self):
        # PRESERVE: sin sesión no hay estructura de aplicación.
        html = self.client.get(reverse('login')).content.decode()
        self.assertNotIn('id="ds-menu"', html)
        self.assertNotIn('id="ds-tabbar"', html)
