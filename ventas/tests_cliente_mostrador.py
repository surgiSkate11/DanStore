"""Mostrador: la venta sin identificación usa el consumidor final y el cliente nuevo valida su cédula/RUC."""
import uuid
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from clientes.validadores import MENSAJE_CEDULA_RUC_INVALIDO
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto

from .models import CONSUMIDOR_FINAL_SRI, Venta

CEDULA_VALIDA = '1710034065'
CEDULA_DIGITO_MALO = '1710034066'


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('mostrador')
        tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        self.producto = Producto.objects.create(
            empresa=self.empresa, nombre='Baguette', tipo_producto=tipo,
            precio=Decimal('2.00'), stock=20, estado='disponible')
        self.client.force_login(self.dueno)

    def vender(self, **extra):
        datos = {'descuento': '0', 'envio': '0', 'otros_gastos': '0', 'descripcion_otros': '', 'notas': '',
                 'metodo_pago': 'efectivo', 'ruc_cliente': '', 'productos': [str(self.producto.pk)],
                 'token_envio': str(uuid.uuid4())}
        datos.update(extra)
        return self.client.post(reverse('crear_venta'), datos)


class VentaSinIdentificacionTests(Base):
    def comprobar_dos_ventas(self, campo):
        self.vender(**{campo: 'Juan Pérez'})
        self.vender(**{campo: 'Ana Gómez'})
        self.assertEqual(Venta.objects.filter(empresa=self.empresa).count(), 2)
        self.assertFalse(Cliente.objects.filter(ruc_cedula='').exists())
        consumidor = Cliente.objects.get(ruc_cedula=CONSUMIDOR_FINAL_SRI)
        nombres = set()
        for venta in Venta.objects.filter(empresa=self.empresa):
            self.assertEqual(venta.cliente, consumidor)
            nombres.add(venta.nombre_cliente)
        # Cada factura conserva el nombre que escribió el cajero; la fila compartida no se renombra.
        self.assertEqual(nombres, {'Juan Pérez', 'Ana Gómez'})
        self.assertNotIn(consumidor.nombre, nombres)
        self.assertTrue(consumidor.empresas.filter(pk=self.empresa.pk).exists())

    def test_dos_ventas_con_nombre_nuevo_en_cliente_id_no_chocan(self):
        self.comprobar_dos_ventas('cliente_id')

    def test_dos_ventas_con_nombre_nuevo_en_nombre_cliente_no_chocan(self):
        self.comprobar_dos_ventas('nombre_cliente')

    def test_un_cliente_de_la_empresa_con_ese_nombre_se_reutiliza(self):
        existente = Cliente.objects.create(nombre='Lucia', ruc_cedula=CEDULA_VALIDA)
        existente.empresas.add(self.empresa)
        self.vender(cliente_id='Lucia')
        venta = Venta.objects.get(empresa=self.empresa)
        self.assertEqual(venta.cliente, existente)
        self.assertEqual(venta.nombre_cliente, 'Lucia')
        self.assertFalse(Cliente.objects.filter(ruc_cedula=CONSUMIDOR_FINAL_SRI).exists())

    def test_un_cliente_de_otra_empresa_con_ese_nombre_no_se_usa(self):
        otra, _ = crear_empresa_con_dueno('otra-mostrador')
        ajeno = Cliente.objects.create(nombre='Lucia', ruc_cedula=CEDULA_VALIDA, email='lucia@otra.com')
        ajeno.empresas.add(otra)
        self.vender(cliente_id='Lucia')
        venta = Venta.objects.get(empresa=self.empresa)
        self.assertNotEqual(venta.cliente, ajeno)
        self.assertEqual(venta.cliente.ruc_cedula, CONSUMIDOR_FINAL_SRI)
        self.assertFalse(ajeno.empresas.filter(pk=self.empresa.pk).exists())


class CrearClienteDesdeMostradorTests(Base):
    def crear(self, **extra):
        datos = {'action': 'crear_cliente', 'nombre': 'Marta Vera', 'ruc_cedula': CEDULA_VALIDA,
                 'email': '', 'telefono': '', 'direccion': ''}
        datos.update(extra)
        return self.client.post(reverse('crear_venta'), datos)

    def test_cedula_con_digito_verificador_correcto_se_crea(self):
        resp = self.crear()
        self.assertTrue(resp.json()['success'])
        cliente = Cliente.objects.get(ruc_cedula=CEDULA_VALIDA)
        self.assertTrue(cliente.empresas.filter(pk=self.empresa.pk).exists())

    def test_cedula_con_digito_verificador_malo_se_rechaza(self):
        resp = self.crear(ruc_cedula=CEDULA_DIGITO_MALO)
        data = resp.json()
        self.assertFalse(data['success'])
        self.assertEqual(data['error'], MENSAJE_CEDULA_RUC_INVALIDO)
        self.assertFalse(Cliente.objects.filter(ruc_cedula=CEDULA_DIGITO_MALO).exists())

    def test_la_cedula_con_guiones_se_guarda_limpia(self):
        resp = self.crear(ruc_cedula='171-003-4065')
        self.assertTrue(resp.json()['success'])
        self.assertTrue(Cliente.objects.filter(ruc_cedula=CEDULA_VALIDA).exists())

    def test_un_cliente_ya_ligado_a_la_empresa_se_reutiliza_aunque_su_numero_sea_antiguo(self):
        antiguo = Cliente.objects.create(nombre='Antiguo', ruc_cedula=CEDULA_DIGITO_MALO)
        antiguo.empresas.add(self.empresa)
        resp = self.crear(ruc_cedula=CEDULA_DIGITO_MALO)
        data = resp.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['cliente']['nombre'], 'Antiguo')
        self.assertEqual(Cliente.objects.filter(ruc_cedula=CEDULA_DIGITO_MALO).count(), 1)

    def test_campos_obligatorios_siguen_igual(self):
        data = self.crear(nombre='').json()
        self.assertEqual(data, {'success': False, 'error': 'El Nombre y RUC/Cédula son obligatorios.'})
