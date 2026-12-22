"""Referidos R0a (S10): correos transaccionales con plantillas que administra el superadmin.

Un fallo de correo nunca rompe el flujo que lo pidió: `enviar_transaccional` devuelve False y registra el error.
"""
from unittest import mock

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase

from .correos import PLANTILLAS_POR_DEFECTO, enviar_transaccional, renderizar
from .models import PlantillaCorreo


class RenderizarTests(TestCase):
    def test_sin_plantilla_guardada_usa_la_de_fabrica(self):
        asunto, texto, html = renderizar('verificacion_correo', {'nombre': 'Ana', 'tienda': 'Pan & Co', 'codigo': '123456'})
        self.assertIn('123456', asunto + texto)
        self.assertIn('Pan &amp; Co', html)
        self.assertIn('Ana', texto)

    def test_la_plantilla_del_superadmin_manda_y_las_variables_se_escapan(self):
        PlantillaCorreo.objects.create(clave='premio_ganado', asunto='¡{nombre}, ganaste!',
                                       cuerpo='Tu premio: {premio}. Vence el {vence}.', texto_boton='Ver mi premio')
        asunto, texto, html = renderizar('premio_ganado', {
            'nombre': 'Luis', 'premio': '<script>alert(1)</script>', 'vence': '31/12/2026',
            'boton_url': 'https://tienda.example.com/mis-premios/'})
        self.assertEqual(asunto, '¡Luis, ganaste!')
        self.assertIn('<script>alert(1)</script>', texto)  # el texto plano no interpreta HTML
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertIn('href="https://tienda.example.com/mis-premios/"', html)
        self.assertIn('Ver mi premio', html)
        self.assertNotIn('<img', html)

    def test_una_variable_desconocida_o_faltante_no_rompe(self):
        PlantillaCorreo.objects.create(clave='premio_ganado', asunto='Hola {nombre} {inexistente}',
                                       cuerpo='{ {premio} }', texto_boton='')
        asunto, texto, _ = renderizar('premio_ganado', {'nombre': 'Ana'})
        self.assertEqual(asunto, 'Hola Ana {inexistente}')
        self.assertIn('{ {premio} }', texto)

    def test_el_boton_solo_acepta_direcciones_http(self):
        _, _, html = renderizar('premio_ganado', {'boton_url': 'javascript:alert(1)'})
        self.assertNotIn('javascript:', html)

    def test_todas_las_claves_tienen_plantilla_de_fabrica(self):
        self.assertEqual({c for c, _ in PlantillaCorreo.CLAVE_CHOICES}, set(PLANTILLAS_POR_DEFECTO))


class EnviarTransaccionalTests(TestCase):
    def test_envia_con_el_smtp_del_panel(self):
        with mock.patch('empresas.correos.enviar_correo_saas', return_value=1) as enviar:
            self.assertTrue(enviar_transaccional('verificacion_correo', 'ana@example.com', {'codigo': '123456'}))
        args, kwargs = enviar.call_args
        self.assertEqual(args[2], ['ana@example.com'])
        self.assertIn('123456', kwargs['html_message'])

    def test_un_fallo_del_correo_devuelve_false_y_no_lanza(self):
        for efecto in (OSError('smtp caído'), ValueError('límite diario'), RuntimeError('raro')):
            with self.subTest(efecto=type(efecto).__name__), \
                    mock.patch('empresas.correos.enviar_correo_saas', side_effect=efecto):
                self.assertFalse(enviar_transaccional('verificacion_correo', 'ana@example.com', {'codigo': '1'}))

    def test_sin_destinatario_no_envia(self):
        with mock.patch('empresas.correos.enviar_correo_saas') as enviar:
            self.assertFalse(enviar_transaccional('verificacion_correo', '', {}))
        enviar.assert_not_called()


class AdminSoloSuperadminTests(TestCase):
    def test_solo_el_superadmin_administra_las_plantillas(self):
        modelo_admin = admin.site._registry[PlantillaCorreo]
        pedido = RequestFactory().get('/')
        pedido.user = User.objects.create_user('staff', password='x', is_staff=True)
        self.assertFalse(modelo_admin.has_module_permission(pedido))
        pedido.user = User.objects.create_superuser('root', 'r@example.com', 'x')
        self.assertTrue(modelo_admin.has_change_permission(pedido))
