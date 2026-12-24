"""PostgreSQL rechaza el carácter NUL en un parámetro de texto (ValueError → 500); SQLite no."""
from decimal import Decimal
from types import SimpleNamespace

from django.test import RequestFactory, TestCase
from django.urls import reverse

from catalogos import utils
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto


class BuscadorDelCatalogoSinNulTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('nul-catalogo')
        tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        Producto.objects.create(empresa=self.empresa, nombre='Baguette', categoria='Panadería',
                                tipo_producto=tipo, precio=Decimal('2.00'), stock=5, estado='disponible')
        self.client.force_login(self.dueno)

    def test_pantallas_del_catalogo_con_nul_responden_200(self):
        for nombre in ('generar_catalogo', 'preview_catalogo', 'contar_productos_catalogo'):
            for busqueda in ('\x00', 'bag\x00'):
                resp = self.client.get(reverse(nombre), {'busqueda': busqueda})
                self.assertEqual(resp.status_code, 200, f'{nombre} {busqueda!r}')

    def filtrar(self, busqueda):
        # El formulario ya rechaza el NUL, pero el filtro no debe depender de eso: se le pasa un formulario válido.
        request = RequestFactory().get('/')
        request.empresa = self.empresa
        form = SimpleNamespace(is_valid=lambda: True, cleaned_data={'busqueda': busqueda})
        return list(utils.apply_catalog_filters(request, form))

    def test_filtro_con_nul_no_falla(self):
        self.assertEqual(self.filtrar('\x00'), list(Producto.objects.filter(empresa=self.empresa)))

    def test_filtro_ignora_el_nul(self):
        self.assertEqual([p.nombre for p in self.filtrar('bag\x00')], ['Baguette'])
