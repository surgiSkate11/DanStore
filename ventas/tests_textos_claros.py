"""Textos claros y acciones después de vender (odd/tasks/lote-2-diseno.md, T2, S2 y S6)."""
import re
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from ventas.models import DetalleVenta, Venta


class DespuesDeVenderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-postventa')
        cliente = Cliente.objects.create(nombre='Ana', ruc_cedula='1712345678')
        cliente.empresas.add(cls.empresa)
        producto = Producto.objects.create(empresa=cls.empresa, nombre='Taza', precio=Decimal('5.00'), stock=5)
        cls.venta = Venta.objects.create(empresa=cls.empresa, cliente=cliente)
        DetalleVenta.objects.create(venta=cls.venta, producto=producto, precio_unitario=Decimal('5.00'))

    def detalle(self, nueva):
        self.client.force_login(self.dueno)
        url = reverse('detalle_venta', args=[self.venta.id]) + ('?nueva=1' if nueva else '')
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()

    def test_acciones_en_orden_nueva_venta_ver_factura_imprimir(self):
        html = self.detalle(nueva=True)
        posiciones = [html.index(marca) for marca in ('id="btn-nueva-venta"', 'id="btn-ver-factura"', 'id="btn-imprimir-ticket"')]
        self.assertEqual(posiciones, sorted(posiciones))
        for texto in ('Nueva venta', 'Ver factura', 'Imprimir', 'Descargar PDF', 'Compartir'):
            self.assertIn(texto, html)
        self.assertIn('href="#factura"', html)
        self.assertIn('id="factura"', html)

    def test_sin_botones_repetidos_despues_de_vender(self):
        html = self.detalle(nueva=True)
        self.assertEqual(html.count('compartirDocumento(this.dataset.url'), 1)
        self.assertNotIn('Imprimir Ticket', html)
        self.assertNotIn('Volver a Ventas', html)
        self.assertIn('Ir al listado de ventas', html)

    def test_el_detalle_normal_conserva_su_barra_de_acciones(self):
        html = self.detalle(nueva=False)
        self.assertNotIn('id="btn-nueva-venta"', html)
        self.assertIn('compartirDocumento(this.dataset.url', html)
        self.assertIn('Descargar PDF', html)
        self.assertIn('Ir al listado de ventas', html)

    def test_descargar_pdf_no_abre_una_pestana_vacia(self):
        pdf = reverse('factura_pdf', args=[self.venta.id])
        for nueva in (True, False):
            html = self.detalle(nueva=nueva)
            self.assertIsNone(re.search(rf'href="{re.escape(pdf)}"[^>]*target="_blank"', html))

    def test_enter_respeta_el_foco_y_los_atajos_son_n_y_p(self):
        html = self.detalle(nueva=True)
        self.assertNotIn("e.key === 'Enter'", html)
        self.assertIn("e.key === 'p' || e.key === 'P'", html)
        self.assertIn("e.key === 'n' || e.key === 'N'", html)
        self.assertIn('<kbd>P</kbd>', html)
        self.assertNotIn('<kbd>Enter</kbd>', html)
        self.assertNotIn('de la barra superior', html)


class ListaDeVentasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-sin-ventas')

    def test_lista_vacia_invita_a_vender_y_no_a_sincronizar(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertNotContains(respuesta, 'Las ventas se crean automáticamente')
        self.assertContains(respuesta, 'Todavía no hay ventas')
        self.assertContains(respuesta, 'Nueva venta')
        self.assertContains(respuesta, 'Deudas por cobrar')
        self.assertNotContains(respuesta, 'Nueva Venta')

    def test_crear_venta_tiene_cancelar_en_vez_de_volver(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('crear_venta'))
        self.assertContains(respuesta, 'id="pvCancelar"')
        self.assertNotContains(respuesta, 'Volver a ventas')

    def test_pantallas_de_ventas_nombran_su_destino(self):
        self.client.force_login(self.dueno)
        for nombre in ('configuracion_facturas', 'lista_deudas'):
            with self.subTest(pantalla=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertContains(respuesta, 'Ir a ventas')
                self.assertNotContains(respuesta, 'Volver a Ventas')


class BusquedaDeProductosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-busqueda')
        for nombre, marca in (('Camiseta', 'Norte'), ('Gorra', 'Norte'), ('Taza', 'Sur')):
            Producto.objects.create(empresa=cls.empresa, nombre=nombre, marca=marca, precio=Decimal('1.00'), stock=1)

    def test_el_buscador_dice_que_campos_busca(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('lista_productos'))
        self.assertContains(respuesta, 'type="search" name="busqueda"')
        self.assertContains(respuesta, 'Busca todas las palabras, sin importar tildes')
        for campo in ('nombre', 'marca', 'categoría', 'color', 'variante', 'descripción', 'tipo'):
            self.assertContains(respuesta, campo)
        self.assertNotContains(respuesta, 'productos para')
        self.assertContains(respuesta, 'Importar Excel/CSV')

    def test_con_busqueda_muestra_cuantos_encontro_y_como_limpiarla(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('lista_productos'), {'busqueda': 'norte', 'estado': 'disponible'})
        self.assertContains(respuesta, '2 productos para «norte»')
        self.assertContains(respuesta, 'Limpiar búsqueda')
        self.assertContains(respuesta, 'href="?categoria=&amp;tipo_producto=&amp;estado=disponible"')


class FormularioGenericoSaasTests(TestCase):
    def test_volver_y_cancelar_no_dependen_del_historial(self):
        root = User.objects.create_superuser('root_textos', 'root@example.com', 'Clave-prueba-123')
        self.client.force_login(root)
        respuesta = self.client.get(reverse('saas_crear_registro', args=['empresas', 'plan']))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'history.back')
        self.assertContains(respuesta, 'Volver a la lista')
