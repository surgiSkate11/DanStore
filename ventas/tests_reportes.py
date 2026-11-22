"""Sprint 1 / T1b (3.10.1): los reportes cuentan solo ventas cerradas (S3, L13).

Cada prueba crea una venta en cada estado para una empresa y comprueba, por las vistas
o por los métodos públicos del modelo, que solo la `completada` entra en ingresos y conteos.
"""
import csv
import io
import json
from decimal import Decimal

from django.core.cache import cache
from django.urls import reverse
from django.test import TestCase

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto
from usuarios.models import UserProfile
from ventas.models import DetalleVenta, Venta

# estado -> total de la venta. Cada total es distinto y la suma de los demás nunca da el de `completada`.
TOTALES = {
    'completada': Decimal('100.00'),
    'pendiente_pago': Decimal('1000.00'),
    'pagado': Decimal('2000.00'),
    'en_preparacion': Decimal('4000.00'),
    'listo': Decimal('8000.00'),
    'anulada': Decimal('16000.00'),
}
TOTAL_CERRADO = TOTALES['completada']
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

    def test_ingresos_del_mes_cuentan_solo_la_venta_cerrada(self):
        self.assertEqual(self.pedir().context['ventas_mes'], TOTAL_CERRADO)

    def test_grafica_diaria_suma_solo_la_venta_cerrada(self):
        totales = json.loads(self.pedir().context['totales_chart'])
        self.assertEqual(sum(totales), float(TOTAL_CERRADO))

    def test_productos_mas_vendidos_incluyen_solo_la_venta_cerrada(self):
        productos = json.loads(self.pedir().context['productos_mas_vendidos_json'])
        self.assertEqual(
            [(p['producto__nombre'], p['cantidad'], p['ingresos']) for p in productos],
            [('Producto completada', 1, float(TOTAL_CERRADO))],
        )

    def test_rentabilidad_cuenta_solo_la_venta_cerrada(self):
        resumen = self.pedir().context['metricas_rentabilidad']['resumen']
        self.assertEqual(resumen['unidades_vendidas'], 1)
        self.assertEqual(resumen['ventas_registradas'], 1)
        self.assertEqual(resumen['utilidad_total'], TOTAL_CERRADO / 2)


class TenantReportesTests(ReportesBase):
    """Reportes avanzados (`tenant_reportes`): KPIs, gráficas, rankings y exportación."""

    def pedir(self, **params):
        respuesta = self.client.get(reverse('tenant_reportes'), params)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_ingresos_cuentan_solo_la_venta_cerrada(self):
        self.assertEqual(self.pedir().context['total_ingresos'], TOTAL_CERRADO)

    def test_cantidad_de_ventas_cuenta_solo_la_venta_cerrada(self):
        self.assertEqual(self.pedir().context['total_ventas'], 1)

    def test_ticket_promedio_usa_solo_la_venta_cerrada(self):
        self.assertEqual(self.pedir().context['ticket_promedio'], TOTAL_CERRADO)

    def test_productos_mas_exitosos_incluyen_solo_la_venta_cerrada(self):
        top = list(self.pedir().context['top_productos'])
        self.assertEqual(
            [(p['producto__nombre'], p['cantidad_vendida'], p['ingresos']) for p in top],
            [('Producto completada', 1, TOTAL_CERRADO)],
        )

    def test_mejores_clientes_cuentan_solo_la_venta_cerrada(self):
        top = list(self.pedir().context['top_clientes'])
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]['num_compras'], 1)
        self.assertEqual(top[0]['total_comprado'], TOTAL_CERRADO)

    def test_grafica_diaria_suma_solo_la_venta_cerrada(self):
        totales = json.loads(self.pedir(dias=30).context['totales_chart'])
        self.assertEqual(sum(totales), float(TOTAL_CERRADO))

    def test_grafica_mensual_suma_solo_la_venta_cerrada(self):
        totales = json.loads(self.pedir(dias=365).context['totales_chart'])
        self.assertEqual(sum(totales), float(TOTAL_CERRADO))

    def test_rentabilidad_cuenta_solo_la_venta_cerrada(self):
        resumen = self.pedir().context['metricas_rentabilidad']['resumen']
        self.assertEqual(resumen['unidades_vendidas'], 1)
        self.assertEqual(resumen['utilidad_total'], TOTAL_CERRADO / 2)

    def test_exportacion_csv_del_periodo_incluye_solo_la_venta_cerrada(self):
        respuesta = self.client.get(reverse('tenant_reportes'), {'export': 'csv'})
        self.assertEqual(respuesta.status_code, 200)
        filas = list(csv.reader(io.StringIO(respuesta.content.decode('utf-8-sig'))))
        ventas = filas[4:]  # 3 filas de título y la cabecera
        self.assertEqual([fila[0] for fila in ventas], [str(self.ventas['completada'].id)])
        self.assertEqual(ventas[0][5], str(TOTAL_CERRADO))
        self.assertEqual(ventas[0][6], 'Completada')

    def test_exportacion_excel_del_periodo_incluye_solo_la_venta_cerrada(self):
        import openpyxl

        respuesta = self.client.get(reverse('tenant_reportes'), {'export': 'excel'})
        self.assertEqual(respuesta.status_code, 200)
        hoja = openpyxl.load_workbook(io.BytesIO(respuesta.content)).active
        ids = [fila[0] for fila in hoja.iter_rows(min_row=5, values_only=True) if fila[0] is not None]
        self.assertEqual(ids, [self.ventas['completada'].id])


class ClientesReportesTests(ReportesBase):
    """Total gastado y cantidad de compras por cliente."""

    def test_lista_de_clientes_cuenta_solo_la_venta_cerrada(self):
        respuesta = self.client.get(reverse('lista_clientes'))
        self.assertEqual(respuesta.status_code, 200)
        datos = [d for d in respuesta.context['clientes_data'] if d['cliente'] == self.cliente]
        self.assertEqual(len(datos), 1)
        self.assertEqual(datos[0]['total_comprado'], TOTAL_CERRADO)
        self.assertEqual(datos[0]['cantidad_compras'], 1)
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_CERRADO)

    def test_detalle_del_cliente_cuenta_solo_la_venta_cerrada(self):
        respuesta = self.client.get(reverse('detalle_cliente', args=[self.cliente.id]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['total_gastado'], TOTAL_CERRADO)
        self.assertEqual(respuesta.context['cantidad_productos'], 1)
        self.assertEqual([p.nombre for p in respuesta.context['productos']], ['Producto completada'])

    def test_exportacion_de_clientes_suma_solo_la_venta_cerrada(self):
        respuesta = self.client.get(reverse('exportar_clientes_csv'))
        self.assertEqual(respuesta.status_code, 200)
        filas = list(csv.reader(io.StringIO(respuesta.content.decode('utf-8-sig'))))
        fila = next(f for f in filas if len(f) > 4 and f[1] == self.cliente.ruc_cedula)
        self.assertEqual(Decimal(fila[4]), TOTAL_CERRADO)

    def test_cantidad_de_ventas_del_cliente_cuenta_solo_la_venta_cerrada(self):
        self.assertEqual(self.cliente.cantidad_ventas(self.empresa), 1)

    def test_total_de_compras_del_cliente_cuenta_solo_la_venta_cerrada(self):
        self.assertEqual(self.cliente.total_compras(self.empresa), TOTAL_CERRADO)

    def test_las_compras_de_otra_empresa_no_se_cuentan(self):
        self.assertEqual(self.cliente.total_compras(self.otra_empresa), TOTAL_OTRA_EMPRESA)
        self.assertEqual(self.cliente.cantidad_ventas(self.otra_empresa), 1)
        respuesta = self.client.get(reverse('lista_clientes'))
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_CERRADO)


class VentasReportesTests(ReportesBase):
    """Totales de la lista de ventas y compras previas en el formulario de venta."""

    def test_lista_de_ventas_suma_solo_la_venta_cerrada(self):
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_CERRADO)

    def test_lista_de_ventas_cuenta_solo_la_factura_cerrada(self):
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(respuesta.context['total_facturas'], 1)

    def test_lista_de_ventas_sigue_mostrando_todos_los_pedidos(self):
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(
            {v.id for v in respuesta.context['ventas']}, {v.id for v in self.ventas.values()},
        )

    def test_formulario_de_venta_cuenta_solo_las_compras_cerradas_del_cliente(self):
        respuesta = self.client.get(reverse('crear_venta'))
        self.assertEqual(respuesta.status_code, 200)
        cliente = next(c for c in respuesta.context['clientes'] if c['nombre'] == self.cliente.nombre)
        self.assertEqual(cliente['compras'], 1)

    def test_otra_empresa_no_ve_las_ventas_de_esta(self):
        self.client.force_login(self.otro_dueno)
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertEqual(respuesta.context['total_ventas'], TOTAL_OTRA_EMPRESA)
        self.assertEqual(respuesta.context['total_facturas'], 1)
