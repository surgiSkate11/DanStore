"""Color de marca validado en el servidor (S1-S4 de odd/tasks/validar-color-marca.md).

Regla (S3): un color válido es exactamente `#RRGGBB`. El atajo de 3 dígitos (`#fff`) se RECHAZA:
la regla dice "exactamente # + 6 dígitos" y el selector de color del navegador siempre envía 6.
"""
import re

from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.models import COLOR_MARCA_POR_DEFECTO, Empresa, StorefrontConfig
from empresas.testing import crear_empresa_con_dueno
from tiendita_project.tests_interfaz import dar_plan
from ventas.models import Venta

CLAVE = 'Clave-prueba-123'
HOSTILES = ['red;}body{display:none', '#12345', '#GGGGGG', 'expression(x)', '#fff', '#1234567', 'red', '#12 456']
MENSAJE = 'El color de la marca debe tener el formato #RRGGBB (por ejemplo #4338CA).'
MENSAJE_NEUTRO = 'El color debe tener el formato #RRGGBB (por ejemplo #4338CA).'
# campo -> (mensaje de la vista, color por defecto, nombre del filtro en las plantillas)
OTROS = {
    'color_fondo': ('El color del fondo debe tener el formato #RRGGBB (por ejemplo #4338CA).', '#FAF9F7'),
    'color_cabecera': ('El color de la cabecera debe tener el formato #RRGGBB (por ejemplo #4338CA).', '#FAF9F7'),
    'color_texto': ('El color del texto debe tener el formato #RRGGBB (por ejemplo #4338CA).', '#1A1611'),
}


class ColorBase(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('marca')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('rival')
        dar_plan(self.empresa, 'tienda')
        dar_plan(self.otra, 'tienda')
        self.client.login(username='dueno_marca', password=CLAVE)
        self.url = reverse('configuracion_tienda')

    def guardar(self, color, **extra):
        datos = {'nombre_empresa': 'Nombre Nuevo', 'color_primario': color}
        datos.update(extra)
        return self.client.post(self.url, datos, follow=True)

    def color_guardado(self):
        return Empresa.objects.get(pk=self.empresa.pk).color_primario


class GuardarDesdeMiTiendaTests(ColorBase):
    def test_un_color_valido_se_guarda(self):
        r = self.guardar('#9F1239')
        self.assertEqual(self.color_guardado(), '#9F1239')
        self.assertContains(r, 'Configuración de la tienda actualizada con éxito.')

    def test_un_color_valido_en_minusculas_se_guarda_en_mayusculas(self):
        self.guardar('#9f1239')
        self.assertEqual(self.color_guardado(), '#9F1239')

    def test_un_color_invalido_se_rechaza_con_mensaje_y_no_cambia_nada(self):
        antes = Empresa.objects.values().get(pk=self.empresa.pk)
        for hostil in HOSTILES:
            with self.subTest(color=hostil):
                r = self.guardar(hostil, telefono_whatsapp='593999999999')
                self.assertContains(r, MENSAJE)
                self.assertNotContains(r, 'Configuración de la tienda actualizada con éxito.')
                # Ni el color ni ningún otro campo de ese envío quedó a medias.
                self.assertEqual(Empresa.objects.values().get(pk=self.empresa.pk), antes)

    def test_un_color_invalido_no_se_vuelve_a_imprimir_en_la_pagina_de_error(self):
        r = self.guardar('red;}body{display:none')
        self.assertNotContains(r, 'red;}body')

    def test_un_color_vacio_usa_el_color_por_defecto(self):
        Empresa.objects.filter(pk=self.empresa.pk).update(color_primario='#9F1239')
        for vacio in ('', '   '):
            with self.subTest(vacio=repr(vacio)):
                self.guardar(vacio)
                self.assertEqual(self.color_guardado(), COLOR_MARCA_POR_DEFECTO)
                Empresa.objects.filter(pk=self.empresa.pk).update(color_primario='#9F1239')

    def test_sin_el_campo_en_el_envio_usa_el_color_por_defecto(self):
        self.client.post(self.url, {'nombre_empresa': 'Solo nombre'})
        self.assertEqual(self.color_guardado(), COLOR_MARCA_POR_DEFECTO)

    def test_el_dueno_de_una_empresa_no_cambia_el_color_de_otra(self):
        Empresa.objects.filter(pk=self.otra.pk).update(color_primario='#111111')
        self.guardar('#222222', empresa=self.otra.pk, empresa_id=self.otra.pk)
        self.assertEqual(Empresa.objects.get(pk=self.otra.pk).color_primario, '#111111')
        self.assertEqual(self.color_guardado(), '#222222')


class ModeloTests(TestCase):
    def test_el_validador_acepta_solo_rrggbb(self):
        from empresas.validators import validar_color_hex
        for bueno in ('#4338CA', '#abcdef', '#0D6EFD', '#000000'):
            validar_color_hex(bueno)
        for malo in HOSTILES + ['', '4338CA', '#4338CA\n']:
            with self.subTest(color=malo), self.assertRaises(ValidationError) as ctx:
                validar_color_hex(malo)
            self.assertEqual(ctx.exception.messages, [MENSAJE_NEUTRO])

    def test_los_campos_de_color_validan_en_full_clean(self):
        for campo in ('color_primario',) + tuple(OTROS):
            with self.subTest(campo=campo):
                empresa = Empresa(nombre='X', slug='x', **{campo: 'red;}'})
                with self.assertRaises(ValidationError) as ctx:
                    empresa.full_clean(exclude=['slug'])
                self.assertIn(campo, ctx.exception.message_dict)
        Empresa(nombre='X', slug='x').full_clean(exclude=['slug'])  # los valores por defecto son válidos
        base = Empresa.objects.create(nombre='Y', slug='y')
        sf = StorefrontConfig(empresa=base, color_primario='#12345')
        with self.assertRaises(ValidationError) as ctx:
            sf.full_clean()
        self.assertIn('color_primario', ctx.exception.message_dict)
        StorefrontConfig(empresa=base).full_clean()  # el valor por defecto sigue siendo válido


class OtrosColoresDeMiTiendaTests(ColorBase):
    """Fondo, cabecera y texto: la misma regla #RRGGBB que el color de marca."""

    def valor(self, campo):
        return getattr(Empresa.objects.get(pk=self.empresa.pk), campo)

    def test_un_color_valido_se_guarda_en_mayusculas(self):
        for campo in OTROS:
            with self.subTest(campo=campo):
                self.guardar('#9F1239', **{campo: '#abcdef'})
                self.assertEqual(self.valor(campo), '#ABCDEF')

    def test_un_color_invalido_se_rechaza_y_no_se_guarda_nada_del_envio(self):
        antes = Empresa.objects.values().get(pk=self.empresa.pk)
        for campo, (mensaje, _) in OTROS.items():
            for hostil in HOSTILES:
                with self.subTest(campo=campo, color=hostil):
                    r = self.guardar('#9F1239', telefono_whatsapp='593999999999', **{campo: hostil})
                    self.assertContains(r, mensaje)
                    self.assertNotContains(r, 'Configuración de la tienda actualizada con éxito.')
                    self.assertEqual(Empresa.objects.values().get(pk=self.empresa.pk), antes)

    def test_un_color_vacio_o_ausente_usa_el_defecto_de_ese_campo(self):
        for campo, (_, defecto) in OTROS.items():
            for vacio in ('', '  ', None):
                with self.subTest(campo=campo, vacio=repr(vacio)):
                    Empresa.objects.filter(pk=self.empresa.pk).update(**{campo: '#123456'})
                    extra = {} if vacio is None else {campo: vacio}
                    datos = {'nombre_empresa': 'N', 'color_primario': '#9F1239', **extra}
                    self.client.post(self.url, datos)
                    self.assertEqual(self.valor(campo), defecto)

    def test_el_dueno_de_una_empresa_no_cambia_los_colores_de_otra(self):
        Empresa.objects.filter(pk=self.otra.pk).update(color_fondo='#111111', color_cabecera='#111111', color_texto='#111111')
        self.guardar('#9F1239', color_fondo='#222222', color_cabecera='#222222', color_texto='#222222',
                     empresa=self.otra.pk)
        o = Empresa.objects.get(pk=self.otra.pk)
        self.assertEqual((o.color_fondo, o.color_cabecera, o.color_texto), ('#111111',) * 3)
        self.assertEqual(self.valor('color_fondo'), '#222222')


class FiltroSeguroTests(TestCase):
    def render(self, valor):
        return Template('{% load color_marca %}{{ valor|color_marca_seguro }}').render(Context({'valor': valor}))

    def test_devuelve_el_valor_valido_o_el_color_por_defecto(self):
        self.assertEqual(self.render('#9F1239'), '#9F1239')
        for malo in HOSTILES + ['', None]:
            with self.subTest(color=malo):
                self.assertEqual(self.render(malo), COLOR_MARCA_POR_DEFECTO)


class FiltroGeneralTests(TestCase):
    def render(self, valor, defecto):
        return Template('{% load color_marca %}{{ valor|color_seguro:defecto }}').render(
            Context({'valor': valor, 'defecto': defecto}))

    def test_devuelve_el_valor_valido_o_el_defecto_que_se_le_pase(self):
        self.assertEqual(self.render('#abcdef', '#1A1611'), '#abcdef')
        for malo in HOSTILES + ['', None]:
            with self.subTest(color=malo):
                self.assertEqual(self.render(malo, '#1A1611'), '#1A1611')


class ImpresionSeguraTests(ColorBase):
    """S4: un valor viejo inválido (guardado sin pasar por la validación) no llega a CSS, JS ni atributos."""

    def fijar(self, valor):
        # update() se salta las validaciones: simula datos viejos.
        Empresa.objects.filter(pk=self.empresa.pk).update(color_primario=valor)

    def test_tienda_publica_imprime_el_color_por_defecto_en_lugar_del_hostil(self):
        for hostil in ('red;}body{display:none', "');alert(1);//", '"><script>x</script>', 'expression(x)'):
            with self.subTest(color=hostil):
                self.fijar(hostil)
                html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
                self.assertIn(f'--brand: {COLOR_MARCA_POR_DEFECTO};', html)
                self.assertIn(f"getContrastColor('{COLOR_MARCA_POR_DEFECTO}')", html)
                self.assertNotIn('body{display:none', html)
                self.assertNotIn('alert(1)', html)
                self.assertNotIn('expression(x)', html)
                self.assertNotIn('<script>x</script>', html)

    def test_tienda_publica_imprime_el_color_valido(self):
        self.fijar('#9F1239')
        html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        self.assertIn('--brand: #9F1239;', html)
        self.assertIn("getContrastColor('#9F1239')", html)

    def test_tienda_publica_imprime_los_defectos_en_lugar_de_fondo_cabecera_y_texto_hostiles(self):
        hostil = 'red;}body{display:none'
        Empresa.objects.filter(pk=self.empresa.pk).update(color_fondo=hostil, color_cabecera="');alert(1);//", color_texto='"><b>')
        html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        self.assertIn('--surface: #FAF9F7;', html)
        self.assertIn('--header-bg: #FAF9F7;', html)
        self.assertIn('--ink: #1A1611;', html)
        self.assertIn("getContrastColor('#FAF9F7')", html)
        for malo in ('body{display:none', 'alert(1)', '"><b>'):
            self.assertNotIn(malo, html)

    def test_tienda_publica_imprime_fondo_cabecera_y_texto_validos(self):
        Empresa.objects.filter(pk=self.empresa.pk).update(color_fondo='#111111', color_cabecera='#222222', color_texto='#333333')
        html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        for esperado in ('--surface: #111111;', '--header-bg: #222222;', '--ink: #333333;', "getContrastColor('#222222')"):
            self.assertIn(esperado, html)

    def test_mi_tienda_no_reimprime_valores_viejos_invalidos_de_los_otros_colores(self):
        Empresa.objects.filter(pk=self.empresa.pk).update(color_fondo='red;}x', color_cabecera='y;}', color_texto='z;}')
        html = self.client.get(self.url).content.decode()
        for malo in ('red;}x', 'y;}', 'z;}'):
            self.assertNotIn(malo, html)
        self.assertRegex(html, r'name="color_fondo"[^>]*value="#FAF9F7"')
        self.assertRegex(html, r'name="color_texto"[^>]*value="#1A1611"')

    def test_el_titulo_de_mi_tienda_dice_editor_visual(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('Editor visual de Tienda', html)
        self.assertNotIn('Editor Visual', html)

    def test_la_vista_previa_solo_aplica_colores_rrggbb(self):
        html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        bloque = html[html.index("data.type === 'live_preview_update'"):]
        for campo in ('color_primario', 'color_fondo', 'color_cabecera', 'color_texto'):
            self.assertRegex(bloque, r"/\^#\[0-9A-Fa-f\]\{6\}\$/\.test\(data\." + campo + r"\)")

    def test_pedido_publico_imprime_el_color_por_defecto_en_lugar_del_hostil(self):
        cliente = Cliente.objects.create(nombre='C', ruc_cedula='0911111111')
        venta = Venta.objects.create(empresa=self.empresa, cliente=cliente, numero_factura='FAC-000001', canal='tienda')
        url = reverse('pedido_publico', args=[self.empresa.slug, venta.token])
        self.fijar('red;}body{display:none')
        html = self.client.get(url).content.decode()
        self.assertIn(f'--brand: {COLOR_MARCA_POR_DEFECTO};', html)
        self.assertNotIn('body{display:none', html)
        self.fijar('#9F1239')
        self.assertIn('--brand: #9F1239;', self.client.get(url).content.decode())

    def test_pagina_interna_imprime_el_color_por_defecto_en_data_brand_color(self):
        self.fijar('"><i>x</i>')
        html = self.client.get(self.url).content.decode()
        self.assertRegex(html, rf'<body data-brand-color="{COLOR_MARCA_POR_DEFECTO}">')
        self.assertNotIn('<i>x</i>', html)

    def test_la_pagina_mi_tienda_no_reimprime_un_valor_viejo_invalido(self):
        self.fijar('red;}body{display:none')
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('red;}body', html)
        self.assertRegex(html, rf'name="color_primario"[^>]*value="{COLOR_MARCA_POR_DEFECTO}"')
