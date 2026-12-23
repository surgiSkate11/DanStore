"""PostgreSQL rechaza el carácter NUL en un parámetro de texto (ValueError → 500); SQLite no."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto


class BuscadorDeProductosDeVentasSinNulTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('nul-ventas')
        tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        Producto.objects.create(empresa=self.empresa, nombre='Baguette', tipo_producto=tipo,
                                precio=Decimal('2.00'), stock=5, estado='disponible')
        self.client.force_login(self.dueno)

    def test_buscar_con_nul_responde_200(self):
        for q in ('\x00', 'bag\x00uette'):
            resp = self.client.get(reverse('api_buscar_productos'), {'q': q})
            self.assertEqual(resp.status_code, 200, repr(q))

    def test_el_nul_se_ignora_y_sigue_filtrando(self):
        resp = self.client.get(reverse('api_buscar_productos'), {'q': 'bag\x00uette'})
        self.assertEqual([p['nombre'] for p in resp.json()], ['Baguette'])
