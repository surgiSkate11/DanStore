"""Lote 1: páginas de error con código de referencia y errores en JSON para JavaScript."""
import pathlib
import re

from django.conf import settings
from django.test import RequestFactory, TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno
from usuarios.views import error_403_view, error_404_view, error_500_view

BASE = pathlib.Path(settings.BASE_DIR)
PANTALLAS_FETCH = [
    'catalogos/generar_catalogo', 'productos/form_producto', 'sorteos/caja_misteriosa', 'sorteos/cofre',
    'sorteos/gestionar_participantes', 'sorteos/gestionar_premios', 'sorteos/ranking', 'sorteos/ruleta',
    'sorteos/semaforo', 'ventas/lista_deudas',
]


class ReferenciaTests(TestCase):
    def test_cada_respuesta_trae_su_codigo_de_referencia(self):
        r1 = self.client.get(reverse('login'))
        r2 = self.client.get(reverse('login'))
        self.assertRegex(r1['X-Referencia'], r'^[0-9A-F]{8}$')
        self.assertNotEqual(r1['X-Referencia'], r2['X-Referencia'])


class PaginasDeErrorTests(TestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def peticion(self, **headers):
        request = self.rf.get('/algo/', **headers)
        request.referencia = 'ABCD1234'
        return request

    def test_500_muestra_el_codigo_y_lo_registra(self):
        with self.assertLogs('usuarios.views', level='ERROR') as registro:
            r = error_500_view(self.peticion())
        self.assertEqual(r.status_code, 500)
        html = r.content.decode()
        self.assertIn('ABCD1234', html)
        self.assertIn('Lo que estaba guardado no se perdió', html)
        self.assertIn('referencia=ABCD1234', registro.output[0])

    def test_500_sin_peticion_no_falla(self):
        r = error_500_view(None)
        self.assertEqual(r.status_code, 500)

    def test_errores_de_javascript_reciben_json(self):
        casos = [(error_403_view, 403), (error_404_view, 404), (error_500_view, 500)]
        for vista, estado in casos:
            for cabeceras in ({'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}, {'HTTP_ACCEPT': 'application/json'}):
                with self.subTest(estado=estado, cabeceras=cabeceras):
                    r = vista(self.peticion(**cabeceras)) if vista is error_500_view else vista(self.peticion(**cabeceras), None)
                    self.assertEqual(r.status_code, estado)
                    self.assertEqual(r['Content-Type'], 'application/json')
                    self.assertIn(b'"referencia": "ABCD1234"', r.content)
                    self.assertIn(b'"ok": false', r.content)

    def test_404_del_navegador_muestra_pagina_con_codigo(self):
        empresa, dueno = crear_empresa_con_dueno('err404')
        self.client.force_login(dueno)
        r = self.client.get('/no-existe-esta-ruta/')
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, r['X-Referencia'], status_code=404)


class FetchConErroresTests(TestCase):
    def test_las_pantallas_leen_la_respuesta_con_el_lector_comun(self):
        for nombre in PANTALLAS_FETCH:
            with self.subTest(pantalla=nombre):
                texto = (BASE / 'templates' / f'{nombre}.html').read_text(encoding='utf-8')
                self.assertIn('leerRespuestaJSON', texto)
                self.assertIsNone(re.search(r'\.then\(\s*\w+\s*=>\s*\w+\.json\(\)\s*\)', texto))
                self.assertNotIn('await response.json()', texto)

    def test_el_lector_comun_existe_y_avisa_con_toast(self):
        base = (BASE / 'templates' / 'base.html').read_text(encoding='utf-8')
        self.assertIn('async function leerRespuestaJSON(response)', base)
        self.assertIn("showDjangoToast(mensaje, 'error');", base)
