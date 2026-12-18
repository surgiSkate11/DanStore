"""Sprint 1 / T1 (3.10.0): campos y estados de Venta para los pedidos de la tienda (S2, S3, S4)."""
import uuid
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from catalogos.utils import enrich_and_sort_products
from productos.models import Producto
from ventas.admin import VentaAdmin
from ventas.models import ConfiguracionFactura, DetalleVenta, Venta
from ventas.tests import GastosVentaBase


class PedidoBase(GastosVentaBase):
    """Empresa con IVA 15 %, un producto de $100 y otro de $5."""

    def setUp(self):
        super().setUp()
        ConfiguracionFactura.objects.update_or_create(
            empresa=self.empresa, defaults={'porcentaje_iva': Decimal('15.00')},
        )

    def crear_venta(self, **extra):
        return Venta.objects.create(empresa=self.empresa, cliente=self.cliente, **extra)

    def agregar_detalles(self, venta, *precios):
        for precio in precios:
            DetalleVenta.objects.create(venta=venta, producto=self.producto, precio_unitario=Decimal(precio))


class CamposPedidoTests(PedidoBase):
    """S2: campos nuevos de Venta."""

    def test_venta_de_mostrador_nace_con_los_valores_por_defecto(self):
        venta = self.crear_venta()
        venta.refresh_from_db()
        self.assertEqual(venta.estado, 'completada')
        self.assertEqual(venta.canal, 'mostrador')
        self.assertEqual(venta.tipo_entrega, 'retiro')
        self.assertIsNone(venta.fecha_hora_entrega)
        self.assertEqual(venta.telefono_contacto, '')
        self.assertEqual(venta.direccion_entrega, '')

    def test_canales_y_tipos_de_entrega_permitidos(self):
        self.assertEqual([c for c, _ in Venta.CANAL_CHOICES], ['mostrador', 'tienda', 'whatsapp'])
        self.assertEqual([c for c, _ in Venta.TIPO_ENTREGA_CHOICES], ['retiro', 'domicilio'])

    def test_canal_fuera_de_la_lista_se_rechaza(self):
        venta = self.crear_venta(canal='telefono')
        with self.assertRaises(ValidationError) as ctx:
            venta.full_clean(exclude=['numero_factura'])
        self.assertIn('canal', ctx.exception.message_dict)

    def test_tipo_entrega_fuera_de_la_lista_se_rechaza(self):
        venta = self.crear_venta(tipo_entrega='correo')
        with self.assertRaises(ValidationError) as ctx:
            venta.full_clean(exclude=['numero_factura'])
        self.assertIn('tipo_entrega', ctx.exception.message_dict)

    def test_cada_venta_recibe_un_token_distinto(self):
        primera, segunda = self.crear_venta(), self.crear_venta()
        self.assertIsInstance(primera.token, uuid.UUID)
        self.assertNotEqual(primera.token, segunda.token)

    def test_el_token_es_unico_en_la_base(self):
        primera = self.crear_venta()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.crear_venta(token=primera.token)

    def test_el_token_no_se_edita_ni_cambia_al_guardar(self):
        venta = self.crear_venta()
        original = venta.token
        self.assertFalse(Venta._meta.get_field('token').editable)
        venta.notas = 'cambio'
        venta.save()
        venta.refresh_from_db()
        self.assertEqual(venta.token, original)

    def test_domicilio_exige_direccion_de_entrega(self):
        for direccion in ('', '   '):
            venta = self.crear_venta(
                tipo_entrega='domicilio', direccion_entrega=direccion, metodo_pago='transferencia',
            )
            with self.assertRaises(ValidationError) as ctx:
                venta.full_clean(exclude=['numero_factura'])
            self.assertEqual(
                ctx.exception.message_dict['direccion_entrega'],
                ['La dirección es obligatoria para la entrega a domicilio.'],
            )

    def test_domicilio_con_direccion_y_retiro_sin_direccion_son_validos(self):
        domicilio = self.crear_venta(
            tipo_entrega='domicilio', direccion_entrega='Av. Principal 123', metodo_pago='transferencia',
        )
        retiro = self.crear_venta(tipo_entrega='retiro', metodo_pago='efectivo')
        domicilio.full_clean(exclude=['numero_factura'])
        retiro.full_clean(exclude=['numero_factura'])

    def test_efectivo_solo_se_acepta_con_retiro(self):
        venta = self.crear_venta(
            tipo_entrega='domicilio', direccion_entrega='Av. Principal 123', metodo_pago='efectivo',
        )
        with self.assertRaises(ValidationError) as ctx:
            venta.full_clean(exclude=['numero_factura'])
        self.assertEqual(
            ctx.exception.message_dict['metodo_pago'],
            ['El pago en efectivo solo está disponible para retiro; con entrega a domicilio se paga por transferencia.'],
        )

    def test_el_pedido_guarda_hora_y_datos_de_contacto(self):
        venta = self.crear_venta(
            canal='tienda', tipo_entrega='domicilio', direccion_entrega='Av. Principal 123',
            telefono_contacto='0991234567', nombre_cliente='María Pérez', metodo_pago='transferencia',
        )
        venta.refresh_from_db()
        self.assertEqual(venta.telefono_contacto, '0991234567')
        self.assertEqual(venta.direccion_entrega, 'Av. Principal 123')
        self.assertEqual(venta.nombre_cliente, 'María Pérez')


class EstadosPedidoTests(PedidoBase):
    """S3: estados nuevos sin romper completada y anulada."""

    def test_estados_disponibles(self):
        self.assertEqual(
            [e for e, _ in Venta.ESTADO_CHOICES],
            ['completada', 'anulada', 'pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'en_camino'],  # Tienda T4b
        )

    def test_cada_estado_de_pedido_se_guarda_y_valida(self):
        # S15: un pedido de la tienda exige fecha y hora de entrega (martes 24/11/2026 09:00, dentro del horario).
        entrega = datetime(2026, 11, 24, 9, 0, tzinfo=ZoneInfo('America/Guayaquil'))
        for estado in ('pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'completada', 'anulada'):
            venta = self.crear_venta(estado=estado, canal='tienda', fecha_hora_entrega=entrega)
            with mock.patch('django.utils.timezone.now', return_value=entrega.replace(day=23)):
                venta.full_clean(exclude=['numero_factura'])
            venta.refresh_from_db()
            self.assertEqual(venta.estado, estado)

    def test_estado_desconocido_se_rechaza(self):
        venta = self.crear_venta(estado='entregado')
        with self.assertRaises(ValidationError) as ctx:
            venta.full_clean(exclude=['numero_factura'])
        self.assertIn('estado', ctx.exception.message_dict)

    def test_el_estado_por_defecto_sigue_siendo_completada(self):
        self.assertEqual(Venta._meta.get_field('estado').default, 'completada')
        self.assertEqual(Venta._meta.get_field('canal').default, 'mostrador')


class TotalesPedidoTests(PedidoBase):
    """S2: el pedido se calcula igual que una venta de mostrador; calcular_total() no cambia."""

    def test_venta_de_mostrador_mantiene_sus_totales(self):
        venta = self.crear_venta()
        self.agregar_detalles(venta, '100.00')
        venta.calcular_total()
        venta.refresh_from_db()
        self.assertEqual((venta.subtotal, venta.iva, venta.total), (Decimal('100.00'), Decimal('15.00'), Decimal('115.00')))
        self.assertEqual(venta.porcentaje_iva, Decimal('15.00'))

    def test_pedido_de_5_dolares_suma_el_iva_al_final(self):
        pedido = self.crear_venta(canal='tienda', estado='pendiente_pago', metodo_pago='transferencia')
        self.agregar_detalles(pedido, '2.50', '2.50')
        pedido.calcular_total()
        pedido.refresh_from_db()
        self.assertEqual((pedido.subtotal, pedido.iva, pedido.total), (Decimal('5.00'), Decimal('0.75'), Decimal('5.75')))

    def test_pedido_con_descuento_y_envio_usa_la_misma_formula(self):
        pedido = self.crear_venta(
            canal='tienda', estado='pendiente_pago', descuento=Decimal('1.00'), envio=Decimal('2.00'),
        )
        self.agregar_detalles(pedido, '5.00')
        pedido.calcular_total()
        pedido.refresh_from_db()
        # base = 5 - 1 = 4; IVA = 0,60; total = 4 + 0,60 + 2 de envío sin IVA.
        self.assertEqual((pedido.subtotal, pedido.iva, pedido.total), (Decimal('5.00'), Decimal('0.60'), Decimal('6.60')))

    def test_el_porcentaje_guardado_no_cambia_si_la_configuracion_cambia(self):
        pedido = self.crear_venta(canal='tienda', estado='pendiente_pago')
        self.agregar_detalles(pedido, '10.00')
        pedido.calcular_total()
        ConfiguracionFactura.objects.filter(empresa=self.empresa).update(porcentaje_iva=Decimal('0.00'))
        pedido.calcular_total()
        pedido.refresh_from_db()
        self.assertEqual(pedido.porcentaje_iva, Decimal('15.00'))
        self.assertEqual(pedido.total, Decimal('11.50'))


class ReportesYPedidosTests(PedidoBase):
    """S3 (L28): los reportes cuentan una venta cuando se cobra (ESTADOS_COBRADOS)."""

    def test_el_conteo_de_ventas_por_producto_cuenta_solo_las_cobradas(self):
        for estado in ('completada', 'pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'anulada'):
            venta = self.crear_venta(estado=estado)
            self.agregar_detalles(venta, '100.00')
        request = SimpleNamespace(empresa=self.empresa)
        productos = enrich_and_sort_products(request, [Producto.objects.get(pk=self.producto.pk)], 'nombre')
        # completada, pagado, en_preparacion y listo; pendiente_pago y anulada no.
        self.assertEqual(productos[0].ventas_count, 4)


class AdminPedidosTests(PedidoBase):
    def test_admin_muestra_canal_estado_y_token_de_solo_lectura(self):
        from django.contrib import admin as admin_site
        modelo_admin = admin_site.site._registry[Venta]
        self.assertIsInstance(modelo_admin, VentaAdmin)
        self.assertIn('canal', modelo_admin.list_display)
        self.assertIn('estado', modelo_admin.list_display)
        self.assertIn('canal', modelo_admin.list_filter)
        self.assertIn('estado', modelo_admin.list_filter)
        self.assertIn('token', modelo_admin.readonly_fields)


class MigracionPedidosTests(TransactionTestCase):
    """Las migraciones 0012-0014 dejan a las ventas existentes con canal mostrador y un token propio."""

    ANTERIOR = ('ventas', '0011_venta_token_envio')

    def _ejecutor(self):
        return MigrationExecutor(connection)

    def _hojas(self):
        ejecutor = self._ejecutor()
        return [n for n in ejecutor.loader.graph.leaf_nodes()]

    def test_ventas_existentes_reciben_canal_mostrador_y_un_token_distinto(self):
        hojas = self._hojas()
        ejecutor = self._ejecutor()
        ejecutor.migrate([self.ANTERIOR])
        try:
            apps_antes = self._ejecutor().loader.project_state([self.ANTERIOR]).apps
            Empresa = apps_antes.get_model('empresas', 'Empresa')
            Cliente = apps_antes.get_model('clientes', 'Cliente')
            VentaAntes = apps_antes.get_model('ventas', 'Venta')
            empresa = Empresa.objects.create(nombre='Vieja', slug='vieja')
            cliente = Cliente.objects.create(nombre='Cliente Viejo', ruc_cedula='0987654321')
            ids = [
                VentaAntes.objects.create(empresa=empresa, cliente=cliente, numero_factura=f'FAC-00000{i}', estado=estado).pk
                for i, estado in enumerate(['completada', 'completada', 'anulada'], start=1)
            ]

            self._ejecutor().migrate(hojas)

            ventas = list(Venta.objects.filter(pk__in=ids).order_by('pk'))
            self.assertEqual(len(ventas), 3)
            self.assertEqual({v.canal for v in ventas}, {'mostrador'})
            self.assertEqual({v.tipo_entrega for v in ventas}, {'retiro'})
            self.assertEqual([v.estado for v in ventas], ['completada', 'completada', 'anulada'])
            tokens = {v.token for v in ventas}
            self.assertEqual(len(tokens), 3)
            self.assertTrue(all(isinstance(t, uuid.UUID) for t in tokens))
        finally:
            self._ejecutor().migrate(hojas)

    def test_las_migraciones_se_pueden_revertir_y_volver_a_aplicar(self):
        hojas = self._hojas()
        try:
            self._ejecutor().migrate([self.ANTERIOR])
            columnas = [c.name for c in connection.introspection.get_table_description(
                connection.cursor(), Venta._meta.db_table)]
            self.assertNotIn('token', columnas)
            self.assertNotIn('canal', columnas)
        finally:
            self._ejecutor().migrate(hojas)
        columnas = [c.name for c in connection.introspection.get_table_description(
            connection.cursor(), Venta._meta.db_table)]
        self.assertIn('token', columnas)
        self.assertIn('canal', columnas)
