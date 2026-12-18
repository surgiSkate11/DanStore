"""Eliminar un premio o un participante al armar el sorteo.

Las rutas de sorteos/urls.py no tenían el id del participante ni del premio que
piden las vistas, y las plantillas llamaban a direcciones inexistentes: los dos
botones de eliminar daban 404. Las pruebas usan la URL tal como la arma la página.
"""
import re

from django.test import Client, TestCase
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

    def url_de_la_pagina(self, vista, constante, id_objeto, sorteo=None, cliente=None):
        """La URL de eliminar tal como la arma la página: la base sale de {% url %}
        con id 0 en una constante JS y el fetch cambia ese 0 por el id del objeto."""
        sorteo = sorteo or self.sorteo
        html = (cliente or self.client).get(reverse(vista, args=[sorteo.pk])).content.decode()
        m = re.search(r'const %s = "([^"]+)";' % constante, html)
        self.assertIsNotNone(m, f'la página no define {constante} con {{% url %}}')
        self.assertTrue(m.group(1).endswith('/0/'), m.group(1))
        self.assertIn(f'fetch({constante}.replace(/0\\/$/', html)
        return m.group(1)[:-2] + f'{id_objeto}/'

    def url_participante(self, participante=None, cliente=None):
        participante = participante or self.participante
        return self.url_de_la_pagina('gestionar_participantes', 'URL_ELIMINAR_PARTICIPANTE', participante.pk, cliente=cliente)

    def url_premio(self, sorteo_premio=None, cliente=None):
        sorteo_premio = sorteo_premio or self.sorteo_premio
        return self.url_de_la_pagina('gestionar_premios', 'URL_ELIMINAR_PREMIO', sorteo_premio.pk, cliente=cliente)

    def test_las_urls_salen_de_url_y_resuelven_a_las_vistas(self):
        self.assertEqual(self.url_participante(), reverse('eliminar_participante', args=[self.sorteo.pk, self.participante.pk]))
        self.assertEqual(self.url_premio(), reverse('eliminar_premio', args=[self.sorteo.pk, self.sorteo_premio.pk]))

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

    def test_no_elimina_de_otro_sorteo_de_la_misma_empresa(self):
        otro = Sorteo.objects.create(empresa=self.empresa, nombre='Otro sorteo', tipo='ruleta', criterio='manual')
        participante_ajeno = Participante.objects.create(sorteo=otro, cliente=self.cliente)
        premio_ajeno = SorteoPremio.objects.create(sorteo=otro, premio=self.premio, numero_cofre=1)
        # URLs del sorteo propio con ids que pertenecen al otro sorteo.
        for url in (self.url_participante(participante_ajeno), self.url_premio(premio_ajeno)):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 404)
        self.assertTrue(Participante.objects.filter(pk=participante_ajeno.pk).exists())
        self.assertTrue(SorteoPremio.objects.filter(pk=premio_ajeno.pk).exists())

    def test_csrf_sin_token_rechaza_y_con_el_token_de_la_pagina_elimina(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.dueno)
        url_part = self.url_participante(cliente=cliente)
        url_prem = self.url_premio(cliente=cliente)
        token = cliente.cookies['csrftoken'].value
        for url in (url_part, url_prem):
            with self.subTest(url=url, token='sin'):
                self.assertEqual(cliente.post(url).status_code, 403)
        self.assertTrue(Participante.objects.filter(pk=self.participante.pk).exists())
        self.assertTrue(SorteoPremio.objects.filter(pk=self.sorteo_premio.pk).exists())
        # Como lo mandan las páginas: participantes en el FormData, premios en la cabecera.
        self.assertEqual(cliente.post(url_part, {'csrfmiddlewaretoken': token}).status_code, 200)
        self.assertEqual(cliente.post(url_prem, HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertFalse(Participante.objects.filter(pk=self.participante.pk).exists())
        self.assertFalse(SorteoPremio.objects.filter(pk=self.sorteo_premio.pk).exists())

    def test_get_no_elimina(self):
        for url in (self.url_participante(), self.url_premio()):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(Participante.objects.filter(pk=self.participante.pk).exists())
        self.assertTrue(SorteoPremio.objects.filter(pk=self.sorteo_premio.pk).exists())
