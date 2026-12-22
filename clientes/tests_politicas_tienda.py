"""Tienda T4c (S4, LOPDP): política de privacidad y términos públicos de cada tienda, con enlaces en el pie."""
from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno

from . import consentimientos


class PoliticasTests(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, _ = crear_empresa_con_dueno('pan-rico')
        self.empresa.nombre = 'Pan Rico'
        self.empresa.telefono_whatsapp = '593991234567'
        self.empresa.save()
        self.otra, _ = crear_empresa_con_dueno('cafe-luna')
        self.otra.nombre = 'Café Luna'
        self.otra.save()

    def url(self, nombre, empresa=None):
        return reverse(nombre, args=[(empresa or self.empresa).slug])

    def test_la_privacidad_nombra_al_negocio_responsable_y_su_contacto(self):
        respuesta = self.client.get(self.url('tienda_privacidad'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Pan Rico')
        self.assertContains(respuesta, 'Responsable')
        self.assertContains(respuesta, 'https://wa.me/593991234567')
        self.assertNotContains(respuesta, 'Café Luna')

    def test_la_privacidad_explica_finalidad_datos_terceros_y_derechos(self):
        texto = self.client.get(self.url('tienda_privacidad')).content.decode()
        for esperado in ['Para qué usamos tus datos', 'Qué datos recogemos', 'Cloudinary', 'Hosting', 'correo',
                         'Tus derechos', 'acceso', 'rectificación', 'eliminación', 'Mi cuenta', 'revocar']:
            self.assertIn(esperado, texto, esperado)

    def test_las_paginas_muestran_la_version_y_no_la_nota_para_abogados(self):
        for nombre in ('tienda_privacidad', 'tienda_terminos'):
            texto = self.client.get(self.url(nombre)).content.decode()
            self.assertIn(f'Versión {consentimientos.VERSION_TEXTOS}', texto, nombre)
            self.assertNotIn('abogado', texto, nombre)

    def test_los_terminos_nombran_al_negocio(self):
        respuesta = self.client.get(self.url('tienda_terminos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Pan Rico')
        self.assertContains(respuesta, 'Términos')

    def test_sin_whatsapp_se_indica_donde_contactar_sin_enlace_roto(self):
        self.otra.telefono_whatsapp = ''
        self.otra.save()
        respuesta = self.client.get(self.url('tienda_privacidad', self.otra))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'wa.me/')

    def test_tienda_inexistente_o_cerrada_da_404(self):
        self.assertEqual(self.client.get(reverse('tienda_privacidad', args=['no-existe'])).status_code, 404)
        self.empresa.activa = False
        self.empresa.save()
        self.assertEqual(self.client.get(self.url('tienda_privacidad')).status_code, 404)
        self.assertEqual(self.client.get(self.url('tienda_terminos')).status_code, 404)

    def test_el_pie_de_la_tienda_enlaza_las_dos_paginas(self):
        respuesta = self.client.get(self.url('tienda_publica'))
        self.assertContains(respuesta, f'href="{self.url("tienda_privacidad")}"')
        self.assertContains(respuesta, f'href="{self.url("tienda_terminos")}"')
