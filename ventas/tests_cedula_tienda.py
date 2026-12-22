"""Compra robusta T2 (S5): la cédula o RUC del checkout se valida con su dígito verificador, y solo si se escribe."""
from decimal import Decimal

from clientes.models import Cliente
from ventas.models import Venta
from ventas.tests_pedido_publico import PedidoBase

MENSAJE = 'La cédula o RUC no es válido'


class CedulaTiendaTests(PedidoBase):
    def test_una_cedula_con_digito_verificador_malo_se_rechaza_sin_crear_nada(self):
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(cedula='1710034066')))
        self.assertEqual(errores['cedula'], [MENSAJE])
        self.assertNadaCreado(antes)

    def test_una_cedula_valida_crea_el_pedido_y_el_cliente(self):
        self.assertEqual(self.enviar(self.datos(cedula='1710034065')).status_code, 201)
        self.assertEqual(Venta.objects.get().ruc_cliente, '1710034065')
        self.assertTrue(Cliente.objects.filter(ruc_cedula='1710034065').exists())

    def test_un_ruc_valido_se_acepta_y_uno_malo_no(self):
        self.assertEqual(self.enviar(self.datos(cedula='1790016919001')).status_code, 201)
        errores = self.errores(self.enviar(self.datos(cedula='1790016918001')))
        self.assertEqual(errores['cedula'], [MENSAJE])

    def test_espacios_y_guiones_se_limpian_antes_de_guardar(self):
        self.assertEqual(self.enviar(self.datos(cedula=' 171003406-5 ')).status_code, 201)
        self.assertEqual(Venta.objects.get().ruc_cliente, '1710034065')

    def test_sin_cedula_en_un_pedido_pequeno_no_se_pide(self):
        self.assertEqual(self.enviar(self.datos(cedula='')).status_code, 201)

    def test_el_consumidor_final_sigue_valiendo_bajo_el_tope(self):
        self.assertEqual(self.enviar(self.datos(cedula='9999999999999')).status_code, 201)

    def test_sobre_los_50_dolares_sigue_exigiendo_la_cedula_como_antes(self):
        errores = self.errores(self.enviar(self.datos(cantidad=10, cedula='')))
        self.assertEqual(errores['cedula'], ['Para compras de más de $50 se necesita la cédula o el RUC del cliente.'])
        self.assertEqual(self.enviar(self.datos(cantidad=10, cedula='1710034065')).status_code, 201)
        self.assertEqual(Venta.objects.get().total, Decimal('57.50'))

    def test_el_formato_raro_sigue_con_su_mensaje_de_antes(self):
        errores = self.errores(self.enviar(self.datos(cedula='09<script>')))
        self.assertEqual(errores['cedula'], ['La cédula solo puede tener letras y números (de 5 a 20 caracteres).'])
