"""Eliminar un premio o un participante al armar el sorteo.

Las rutas de sorteos/urls.py no tenían el id del participante ni del premio que
piden las vistas, y las plantillas llamaban a direcciones inexistentes: los dos
botones de eliminar daban 404. Las pruebas usan la URL tal como la arma la página.
"""
import re

from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from sorteos.models import Participante, Premio, Sorteo, SorteoPremio


class EliminarAlArmarElSorteoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-eliminar')
        cls.otra_empresa, cls.otro_dueno = crear_empresa_con_dueno('tienda-eliminar-ajena')
        cls.cliente = Cliente.objects.create(nombre='Ana Participante', ruc_cedula='1700000202')
        cls.cliente.empresas.add(cls.empresa)
        cls.premio = Premio.objects.create(empresa=cls.empresa, nombre='Pan gratis', tipo='producto_gratis')
        cls.sorteo = Sorteo.objects.create(
            empresa=cls.empresa, nombre='Sorteo manual', tipo='ruleta', criterio='manual',
        )

    def setUp(self):
        self.participante = Participante.objects.create(sorteo=self.sorteo, cliente=self.cliente)
        self.sorteo_premio = SorteoPremio.objects.create(sorteo=self.sorteo, premio=self.premio, numero_cofre=1)
        self.client.force_login(self.dueno)

    def url_de_la_pagina(self, vista, variable, id_objeto):
        """La URL de eliminar que usa el fetch de la página, con el id del objeto."""
        html = self.client.get(reverse(vista, args=[self.sorteo.pk])).content.decode()
        m = re.search(r'fetch\(`([^`]*eliminar[^`]*)`', html)
        self.assertIsNotNone(m, 'la página no llama a eliminar')
        return m.group(1).replace('${%s}' % variable, str(id_objeto))

    def url_participante(self):
        return self.url_de_la_pagina('gestionar_participantes', 'participanteId', self.participante.pk)

    def url_premio(self):
        return self.url_de_la_pagina('gestionar_premios', 'premioIdAEliminar', self.sorteo_premio.pk)

    def test_eliminar_participante_lo_quita_del_sorteo(self):
        r = self.client.post(self.url_participante())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['success'])
        self.assertFalse(Participante.objects.filter(pk=self.participante.pk).exists())

    def test_eliminar_premio_lo_quita_del_sorteo_y_conserva_el_premio(self):
        r = self.client.post(self.url_premio())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['success'])
        self.assertFalse(SorteoPremio.objects.filter(pk=self.sorteo_premio.pk).exists())
        self.assertTrue(Premio.objects.filter(pk=self.premio.pk).exists())

    def test_otra_empresa_no_puede_eliminar(self):
        urls = (self.url_participante(), self.url_premio())
        self.client.force_login(self.otro_dueno)
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 404)
        self.assertTrue(Participante.objects.filter(pk=self.participante.pk).exists())
        self.assertTrue(SorteoPremio.objects.filter(pk=self.sorteo_premio.pk).exists())

    def test_get_no_elimina(self):
        for url in (self.url_participante(), self.url_premio()):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(Participante.objects.filter(pk=self.participante.pk).exists())
        self.assertTrue(SorteoPremio.objects.filter(pk=self.sorteo_premio.pk).exists())
