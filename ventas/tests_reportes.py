"""Sprint 1 / T1b y T9 (S3, L13, L28): los reportes cuentan una venta cuando se cobra.

Cada prueba crea una venta en cada estado para una empresa y comprueba, por las vistas
o por los métodos públicos del modelo, que `pagado`, `en_preparacion`, `listo` y `completada`
entran en ingresos y conteos, y que `pendiente_pago` y `anulada` no.
"""
import csv
import io
from decimal import Decimal

from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto
from usuarios.models import UserProfile
from ventas import models as ventas_models
from ventas.models import DetalleVenta, Venta

# estado -> total de la venta. Cada total es distinto, así que una suma incorrecta no coincide por casualidad.
TOTALES = {
    'completada': Decimal('100.00'),
    'pendiente_pago': Decimal('1000.00'),
    'pagado': Decimal('2000.00'),
    'en_preparacion': Decimal('4000.00'),
    'listo': Decimal('8000.00'),
    'anulada': Decimal('16000.00'),
    'en_camino': Decimal('32000.00'),  # Tienda T4b: cobrado, va al cliente
}
# L28: se cuenta cuando se cobra.
ESTADOS_QUE_CUENTAN = ('pagado', 'en_preparacion', 'listo', 'en_camino', 'completada')  # Tienda T4b
ESTADOS_QUE_NO_CUENTAN = ('pendiente_pago', 'anulada')
CANTIDAD_COBRADA = len(ESTADOS_QUE_CUENTAN)
TOTAL_COBRADO = sum(TOTALES[e] for e in ESTADOS_QUE_CUENTAN)
TOTAL_OTRA_EMPRESA = Decimal('50000.00')


class ReportesBase(TestCase):
    """Empresa A con una venta (un producto, un detalle) por estado, y empresa B con una venta completada."""

    def setUp(self):
        cache.clear()  # las métricas de rentabilidad se guardan 60 s en caché
        self.empresa, self.dueno = crear_empresa_con_dueno('reportes-a')
        self.otra_empresa, self.otro_dueno = crear_empresa_con_dueno('reportes-b')
        self.cliente = Cliente.objects.create(nombre='Ana García', ruc_cedula='1234567890')
        self.cliente.empresas.add(self.empresa, self.otra_empresa)

        self.ventas = {}
        for estado, total in TOTALES.items():
            self.ventas[estado] = self.crear_venta(self.empresa, estado, total, f'Producto {estado}')
        self.venta_otra = self.crear_venta(self.otra_empresa, 'completada', TOTAL_OTRA_EMPRESA, 'Producto de B')
        # Con el tour de bienvenida pendiente, base.html resuelve una URL (`completar_onboarding`)
        # que no existe; estas pruebas son de reportes, así que el tour ya está completado.
        UserProfile.objects.filter(user__in=[self.dueno, self.otro_dueno]).update(onboarding_completado=True)
        self.client.force_login(self.dueno)

    def nombres_cobrados(self):
        return {f'Producto {e}' for e in ESTADOS_QUE_CUENTAN}

    def crear_venta(self, empresa, estado, total, nombre_producto):
        tipo, _ = TipoProducto.objects.get_or_create(empresa=empresa, nombre='General')
        producto = Producto.objects.create(
            empresa=empresa, nombre=nombre_producto, tipo_producto=tipo,
            precio=total, precio_costo=total / 2, stock=1, estado='vendido',
        )
        venta = Venta.objects.create(
            empresa=empresa, cliente=self.cliente, estado=estado, subtotal=total, total=total,
        )
        DetalleVenta.objects.create(venta=venta, producto=producto, precio_unitario=total)
        return venta


class DashboardReportesTests(ReportesBase):
    """Panel principal (`dashboard_tenant`)."""

    def pedir(self):
        respuesta = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_ingresos_y_ventas_del_mes_cuentan_solo_las_ventas_cobradas(self):
        mes = self.pedir().context['resumen']['mes']
        self.assertEqual(mes['ingresos'], TOTAL_COBRADO)
        self.assertEqual(mes['ventas'], CANTIDAD_COBRADA)
        self.assertEqual(mes['ticket'], TOTAL_COBRADO / CANTIDAD_COBRADA)

    def test_ingresos_y_ventas_de_hoy_cuentan_solo_las_ventas_cobradas(self):
        hoy = self.pedir().context['resumen']['hoy']
        self.assertEqual(hoy['ingresos'], TOTAL_COBRADO)
        self.assertEqual(hoy['ventas'], CANTIDAD_COBRADA)

    def test_por_cobrar_suma_solo_el_pedido_pendiente_de_pago(self):
        por_cobrar = self.pedir().context['resumen']['por_cobrar']
        self.assertEqual(por_cobrar, {'monto': TOTALES['pendiente_pago'], 'cantidad': 1})

    def test_acumulado_del_mes_suma_solo_las_ventas_cobradas(self):
        acumulado = self.pedir().context['acumulado_json']
        self.assertEqual(max(v for v in acumulado['actual'] if v is not None), float(TOTAL_COBRADO))

    def test_utilidad_del_mes_cuenta_solo_las_ventas_cobradas(self):
        self.assertEqual(self.pedir().context['utilidad_mes'], TOTAL_COBRADO / 2)


class TenantReportesTests(ReportesBase):
    """Reportes avanzados (`tenant_reportes`): KPIs, gráficas, rankings y exportación."""

    def pedir(self, **params):
        respuesta = self.client.get(reverse('tenant_reportes'), params)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def ids_cobrados(self):
        return {self.ventas[e].id for e in ESTADOS_QUE_CUENTAN}

    def test_ingresos_cuentan_solo_las_ventas_cobradas(self):
        self.assertEqual(self.pedir().context['kpis']['ingresos'], TOTAL_COBRADO)

    def test_cantidad_de_ventas_cuenta_solo_las_ventas_cobradas(self):
        self.assertEqual(self.pedir().context['kpis']['ventas'], CANTIDAD_COBRADA)

    def test_ticket_promedio_usa_solo_las_ventas_cobradas(self):
        self.assertEqual(self.pedir().context['kpis']['ticket'], TOTAL_COBRADO / CANTIDAD_COBRADA)

    def test_clientes_unicos_cuentan_solo_clientes_con_ventas_cobradas(self):
        self.assertEqual(self.pedir().context['kpis']['clientes'], 1)

    def test_pareto_de_productos_incluye_solo_las_ventas_cobradas(self):
        pareto = self.pedir().context['pareto']
        self.assertEqual(
            {p['nombre']: (p['unidades'], p['ingresos']) for p in pareto['productos']},
            {f'Producto {e}': (1, float(TOTALES[e])) for e in ESTADOS_QUE_CUENTAN},
        )
        self.assertEqual(pareto['total_productos'], CANTIDAD_COBRADA)

    def test_clientes_nuevos_y_recurrentes_cuentan_solo_las_ventas_cobradas(self):
        clientes = self.pedir().context['clientes_tipo']
        self.assertEqual(clientes['total'], 1)
        self.assertEqual(clientes['nuevos']['monto'], float(TOTAL_COBRADO))

    def test_mejores_clientes_cuentan_solo_las_ventas_cobradas(self):
        top = list(self.pedir().context['top_clientes'])
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]['num_compras'], CANTIDAD_COBRADA)
        self.assertEqual(top[0]['total_comprado'], TOTAL_COBRADO)

    def test_grafica_diaria_suma_solo_las_ventas_cobradas(self):
        serie = self.pedir(dias=30).context['serie_json']
        self.assertFalse(serie['mensual'])
        self.assertEqual(sum(serie['ingresos']), float(TOTAL_COBRADO))

    def test_grafica_mensual_suma_solo_las_ventas_cobradas(self):
        serie = self.pedir(dias=365).context['serie_json']
        self.assertTrue(serie['mensual'])
        self.assertEqual(sum(serie['ingresos']), float(TOTAL_COBRADO))

    def test_utilidad_de_la_serie_cuenta_solo_las_ventas_cobradas(self):
        serie = self.pedir(dias=30).context['serie_json']
        self.assertEqual(sum(serie['utilidad']), float(TOTAL_COBRADO / 2))

    def test_rentabilidad_cuenta_solo_las_ventas_cobradas(self):
        contexto = self.pedir().context
        self.assertEqual(contexto['utilidad_total'], TOTAL_COBRADO / 2)
        self.assertEqual(
            {p['producto__nombre'] for p in contexto['top_productos_rentables']}, self.nombres_cobrados(),
        )

    def test_exportacion_csv_del_periodo_incluye_solo_las_ventas_cobradas(self):
        respuesta = self.client.get(reverse('tenant_reportes'), {'export': 'csv'})
        self.assertEqual(respuesta.status_code, 200)
        filas = list(csv.reader(io.StringIO(respuesta.content.decode('utf-8-sig'))))
        ventas = filas[4:]  # 3 filas de título y la cabecera
        self.assertEqual(len(ventas), CANTIDAD_COBRADA)
        self.assertEqual({int(fila[0]) for fila in ventas}, self.ids_cobrados())
        self.assertEqual(sum(Decimal(fila[5]) for fila in ventas), TOTAL_COBRADO)
        self.assertEqual(
            {fila[6] for fila in ventas}, {self.ventas[e].get_estado_display() for e in ESTADOS_QUE_CUENTAN},
        )

    def test_exportacion_excel_del_periodo_incluye_solo_las_ventas_cobradas(self):
        import openpyxl

        respuesta = self.client.get(reverse('tenant_reportes'), {'export': 'excel'})
        self.assertEqual(respuesta.status_code, 200)
        hoja = openpyxl.load_workbook(io.BytesIO(respuesta.content)).active
        ids = [fila[0] for fila in hoja.iter_rows(min_row=5, values_only=True) if fila[0] is not None]
        self.assertEqual(len(ids), CANTIDAD_COBRADA)
        self.assertEqual(set(ids), self.ids_cobrados())


class ClientesReportesTests(ReportesBase):
    """Total gastado y cantidad de compras por cliente."""

    def test_lista_de_clientes_cuenta_solo_las_ventas_cobradas(self):
        respuesta = self.client.get(reverse('lista_clientes'))
        self.assertEqual(respuesta.status_code, 200)
        datos = [d for d in respuesta.context['clientes_data'] if d['cliente'] == self.cliente]
        self.assertEqual(len(datos), 1)
        self.assertEqual(datos[0]['total_comprado'], TOTAL_COBRADO)
        self.assertEqual(datos[0]['cantidad_compras'], CANTIDAD_COBRADA)
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_COBRADO)

    def test_detalle_del_cliente_cuenta_solo_las_ventas_cobradas(self):
        respuesta = self.client.get(reverse('detalle_cliente', args=[self.cliente.id]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['total_gastado'], TOTAL_COBRADO)
        self.assertEqual(respuesta.context['cantidad_productos'], CANTIDAD_COBRADA)
        self.assertEqual({p.nombre for p in respuesta.context['productos']}, self.nombres_cobrados())

    def test_exportacion_de_clientes_suma_solo_las_ventas_cobradas(self):
        respuesta = self.client.get(reverse('exportar_clientes_csv'))
        self.assertEqual(respuesta.status_code, 200)
        filas = list(csv.reader(io.StringIO(respuesta.content.decode('utf-8-sig'))))
        fila = next(f for f in filas if len(f) > 4 and f[1] == self.cliente.ruc_cedula)
        self.assertEqual(Decimal(fila[4]), TOTAL_COBRADO)

    def test_cantidad_de_ventas_del_cliente_cuenta_solo_las_ventas_cobradas(self):
        self.assertEqual(self.cliente.cantidad_ventas(self.empresa), CANTIDAD_COBRADA)

    def test_total_de_compras_del_cliente_cuenta_solo_las_ventas_cobradas(self):
        self.assertEqual(self.cliente.total_compras(self.empresa), TOTAL_COBRADO)

    def test_las_compras_de_otra_empresa_no_se_cuentan(self):
        self.assertEqual(self.cliente.total_compras(self.otra_empresa), TOTAL_OTRA_EMPRESA)
        self.assertEqual(self.cliente.cantidad_ventas(self.otra_empresa), 1)
        respuesta = self.client.get(reverse('lista_clientes'))
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_COBRADO)


class VentasReportesTests(ReportesBase):
    """Totales de la lista de ventas y compras previas en el formulario de venta."""

    def test_lista_de_ventas_suma_solo_las_ventas_cobradas(self):
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_COBRADO)

    def test_lista_de_ventas_cuenta_solo_las_facturas_cobradas(self):
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(respuesta.context['total_facturas'], CANTIDAD_COBRADA)

    def test_lista_de_ventas_sigue_mostrando_todos_los_pedidos(self):
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(
            {v.id for v in respuesta.context['ventas']}, {v.id for v in self.ventas.values()},
        )

    def test_formulario_de_venta_cuenta_solo_las_compras_cobradas_del_cliente(self):
        respuesta = self.client.get(reverse('crear_venta'))
        self.assertEqual(respuesta.status_code, 200)
        cliente = next(c for c in respuesta.context['clientes'] if c['nombre'] == self.cliente.nombre)
        self.assertEqual(cliente['compras'], CANTIDAD_COBRADA)

    def test_otra_empresa_no_ve_las_ventas_de_esta(self):
        self.client.force_login(self.otro_dueno)
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_OTRA_EMPRESA)
        self.assertEqual(respuesta.context['total_facturas'], 1)


class CatalogoMasVendidosTests(ReportesBase):
    """El orden y el filtro "más vendidos" del catálogo usan la misma regla (antes solo `completada`)."""

    def test_mas_vendidos_cuenta_solo_las_ventas_cobradas(self):
        from catalogos.utils import enrich_and_sort_products

        request = RequestFactory().get('/')
        request.empresa = self.empresa
        productos = list(Producto.objects.filter(empresa=self.empresa))
        resultado = enrich_and_sort_products(request, productos, 'mas_vendidos')
        self.assertEqual(
            {p.nombre: p.ventas_count for p in resultado},
            {f'Producto {e}': int(e in ESTADOS_QUE_CUENTAN) for e in TOTALES},
        )


class ReglaUnicaTests(TestCase):
    """L28: una sola definición de «cuándo se cobra», en `ventas.models`."""

    def test_ventas_y_estadisticas_exponen_la_misma_regla(self):
        from dashboard import estadisticas

        self.assertEqual(sorted(ventas_models.ESTADOS_COBRADOS), sorted(ESTADOS_QUE_CUENTAN))
        self.assertEqual(sorted(ventas_models.ESTADOS_NO_COBRADOS), sorted(ESTADOS_QUE_NO_CUENTAN))
        self.assertIs(estadisticas.ESTADOS_COBRADOS, ventas_models.ESTADOS_COBRADOS)
        self.assertIs(estadisticas.ESTADOS_NO_COBRADOS, ventas_models.ESTADOS_NO_COBRADOS)

    def test_cobrados_y_no_cobrados_cubren_todos_los_estados_sin_repetir(self):
        estados = {valor for valor, _ in Venta.ESTADO_CHOICES}
        cobrados, no_cobrados = set(ventas_models.ESTADOS_COBRADOS), set(ventas_models.ESTADOS_NO_COBRADOS)
        self.assertFalse(cobrados & no_cobrados)
        self.assertEqual(cobrados | no_cobrados, estados)
