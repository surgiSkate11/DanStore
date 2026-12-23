"""Referidos R3 (S11): los sorteos y rankings automáticos solo incluyen a clientes con consentimiento vigente."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes import consentimientos
from clientes.cuentas import crear_cuenta
from clientes.models import Cliente, ConsentimientoCliente
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from sorteos.models import Participante, Premio, Sorteo, SorteoPremio
from ventas.models import DetalleVenta, Venta

CLAVE = 'Clave-segura-123'


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('sor-a')
        self.otra, _ = crear_empresa_con_dueno('sor-b')
        self.contador = 0
        self.producto = Producto.objects.create(empresa=self.empresa, nombre='Pan', precio=Decimal('1'), stock=100,
                                                estado='disponible')
        self.con = self.cliente('Carla Consentida', consentimiento=True)
        self.sin_cuenta = self.cliente('Sergio Sinvcuenta', cuenta=False)
        self.sin_consentimiento = self.cliente('Nora Noconsiente')
        self.revocado = self.cliente('Rosa Revocada', consentimiento=True)
        consentimientos.revocar(self.revocado.cuentas_tienda.get(), ConsentimientoCliente.SORTEOS)
        self.otras_finalidades = self.cliente('Pablo Promociones')
        consentimientos.otorgar(self.otras_finalidades.cuentas_tienda.get(), ConsentimientoCliente.PROMOCIONES)
        self.client.force_login(self.dueno)

    def cliente(self, nombre, cuenta=True, consentimiento=False, vinculo='fk'):
        """Cliente de la empresa; con `cuenta` tiene cuenta de la tienda (ligada por FK o solo por cédula)."""
        self.contador += 1
        cedula = f'17{self.contador:08d}'
        cliente = Cliente.objects.create(nombre=nombre, ruc_cedula=cedula)
        cliente.empresas.add(self.empresa)
        if cuenta:
            cuenta_tienda = crear_cuenta(self.empresa, nombre, f'09966{self.contador:05d}',
                                         f'c{self.contador}@example.com', CLAVE, cedula=cedula)
            if vinculo == 'fk':
                type(cuenta_tienda).objects.filter(pk=cuenta_tienda.pk).update(cliente=cliente)
            if consentimiento:
                consentimientos.otorgar(cuenta_tienda, ConsentimientoCliente.SORTEOS)
        return cliente

    def venta(self, cliente, total='10.00', empresa=None, cantidad=1):
        venta = Venta.objects.create(empresa=empresa or self.empresa, cliente=cliente, estado='completada')
        Venta.objects.filter(pk=venta.pk).update(total=Decimal(total), fecha=timezone.now())
        for _ in range(cantidad):
            DetalleVenta.objects.create(venta=venta, producto=self.producto, precio_unitario=Decimal('1'))
        return venta

    def sorteo(self, criterio, **extra):
        return Sorteo.objects.create(empresa=self.empresa, nombre='Sorteo', tipo='ruleta', criterio=criterio, **extra)

    def nombres(self, sorteo):
        return sorted(sorteo.obtener_participantes().values_list('nombre', flat=True))


class CriteriosAutomaticosTests(Base):
    def test_todos_solo_incluye_a_quienes_tienen_el_consentimiento_vigente(self):
        self.assertEqual(self.nombres(self.sorteo('todos')), ['Carla Consentida'])

    def test_el_vinculo_por_cedula_sin_fk_tambien_vale(self):
        solo_cedula = self.cliente('Cedula Consentida', consentimiento=True, vinculo='cedula')
        self.assertIn('Cedula Consentida', self.nombres(self.sorteo('todos')))
        self.assertTrue(solo_cedula.pk)

    def test_compras_hoy(self):
        for cliente in (self.con, self.sin_cuenta, self.sin_consentimiento, self.revocado):
            self.venta(cliente)
        self.assertEqual(self.nombres(self.sorteo('compras_hoy')), ['Carla Consentida'])

    def test_monto_minimo(self):
        for cliente in (self.con, self.sin_cuenta, self.sin_consentimiento):
            self.venta(cliente, '50.00')
        self.assertEqual(self.nombres(self.sorteo('monto_minimo', monto_minimo=Decimal('20'))), ['Carla Consentida'])

    def test_cantidad_productos(self):
        for cliente in (self.con, self.sin_cuenta, self.sin_consentimiento):
            self.venta(cliente, cantidad=3)
        self.assertEqual(self.nombres(self.sorteo('cantidad_productos', cantidad_minima=2)), ['Carla Consentida'])

    def test_top_compradores_toma_los_mejores_entre_todos_y_luego_filtra(self):
        self.venta(self.sin_cuenta, '500.00')
        self.venta(self.con, '10.00')
        self.assertEqual(self.nombres(self.sorteo('top_compradores', top_cantidad=2)), ['Carla Consentida'])

    def test_un_consentimiento_de_otra_tienda_no_vale_aunque_comparta_la_cedula(self):
        cliente = self.cliente('Dos Tiendas', cuenta=False)
        cuenta_otra = crear_cuenta(self.otra, 'Dos Tiendas', '0997700001', 'dos@example.com', CLAVE,
                                   cedula=cliente.ruc_cedula)
        consentimientos.otorgar(cuenta_otra, ConsentimientoCliente.SORTEOS)
        self.assertNotIn('Dos Tiendas', self.nombres(self.sorteo('todos')))

    def test_una_cedula_vacia_nunca_coincide(self):
        sin_cedula = Cliente.objects.create(nombre='Sin Cedula', ruc_cedula='')
        sin_cedula.empresas.add(self.empresa)
        crear_cuenta(self.empresa, 'Cuenta Sin Cedula', '0997700002', 'sc@example.com', CLAVE, cedula='')
        self.assertNotIn('Sin Cedula', self.nombres(self.sorteo('todos')))

    def test_el_conteo_y_las_pantallas_usan_solo_a_los_consentidos(self):
        sorteo = self.sorteo('todos')
        premio = Premio.objects.create(empresa=self.empresa, nombre='Pan gratis', tipo='producto_gratis')
        SorteoPremio.objects.create(sorteo=sorteo, premio=premio)
        self.assertEqual(sorteo.cantidad_participantes(), 1)
        detalle = self.client.get(reverse('detalle_sorteo', args=[sorteo.pk]))
        self.assertContains(detalle, 'Carla Consentida')
        self.assertNotContains(detalle, 'Nora Noconsiente')
        self.assertNotContains(detalle, 'Sergio Sinvcuenta')
        self.assertNotContains(detalle, 'Rosa Revocada')
        self.assertEqual(detalle.context['cantidad_participantes'], 1)


class SeleccionManualTests(Base):
    """PRESERVE: la selección manual no cambia; el dueño elige a sus participantes a conciencia."""

    def test_los_participantes_agregados_a_mano_siguen_participando(self):
        sorteo = self.sorteo('manual')
        for cliente in (self.con, self.sin_cuenta, self.sin_consentimiento):
            Participante.objects.create(sorteo=sorteo, cliente=cliente)
        self.assertEqual(self.nombres(sorteo), ['Carla Consentida', 'Nora Noconsiente', 'Sergio Sinvcuenta'])

    def test_monto_minimo_sin_monto_configurado_sigue_siendo_manual(self):
        sorteo = self.sorteo('monto_minimo')
        Participante.objects.create(sorteo=sorteo, cliente=self.sin_consentimiento)
        self.assertEqual(self.nombres(sorteo), ['Nora Noconsiente'])

    def test_el_consumidor_final_sigue_excluido(self):
        consumidor = Cliente.objects.create(nombre='Consumidor Final', ruc_cedula='9999999999')
        consumidor.empresas.add(self.empresa)
        sorteo = self.sorteo('manual')
        Participante.objects.create(sorteo=sorteo, cliente=consumidor)
        self.assertEqual(self.nombres(sorteo), [])
