"""PostgreSQL rechaza el carácter NUL en un parámetro de texto (ValueError → 500); SQLite no."""
import json
from decimal import Decimal

from django.test import RequestFactory, TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto
from productos.views import get_categorias_sugeridas


class BuscadoresDeProductosSinNulTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('nul-productos')
        tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        Producto.objects.create(empresa=self.empresa, nombre='Baguette', categoria='Panadería',
                                tipo_producto=tipo, precio=Decimal('2.00'), stock=5, estado='disponible')
        self.client.force_login(self.dueno)

    def categorias_sugeridas(self, q):
        # La vista no tiene URL todavía: se llama directo, como lo haría el enrutador.
        request = RequestFactory().get('/', {'q': q})
        request.user = self.dueno
        request.empresa = self.empresa
        return get_categorias_sugeridas(request)

    def test_categorias_sugeridas_con_nul_responde_200(self):
        for q in ('\x00', 'pan\x00'):
            self.assertEqual(self.categorias_sugeridas(q).status_code, 200, repr(q))

    def test_categorias_sugeridas_ignora_el_nul(self):
        resp = self.categorias_sugeridas('pan\x00')
        self.assertEqual(json.loads(resp.content)['categorias'], ['Panadería'])

    def test_lista_con_nul_en_busqueda_y_categoria_responde_200(self):
        for parametros in ({'busqueda': 'bag\x00'}, {'categoria': 'pan\x00'}, {'busqueda': '\x00'}):
            resp = self.client.get(reverse('lista_productos'), parametros)
            self.assertEqual(resp.status_code, 200, repr(parametros))
