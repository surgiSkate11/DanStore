"""Referidos R0b (S9, S12): emisión idempotente, credenciales cifradas, QR firmado y canje atómico en caja."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core import signing
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from ventas.models import RegistroAuditoria

from . import servicio
from .models import SAL_QR, Cupon
from .servicio import CuponError, anular, buscar_para_canje, canjear_en_caja, emitir

NO_ENCONTRADO = 'No encontramos ese cupón en esta tienda.'


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('cup-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('cup-b')
        self.cuenta = crear_cuenta(self.empresa, 'Ana Pérez', '0991234567', 'ana@example.com', 'Clave-segura-123',
                                   cedula='0102030405')
        self.cuenta_otra = crear_cuenta(self.otra, 'Beto Ruiz', '', 'beto@example.com', 'Clave-segura-123',
                                        cedula='0102030405')
        self.camiseta = self.producto('Camiseta', 5)
        self.gorra = self.producto('Gorra', 3)

    def producto(self, nombre, stock, empresa=None):
        return Producto.objects.create(empresa=empresa or self.empresa, nombre=nombre, precio=Decimal('10.00'),
                                       stock=stock, estado='disponible')

    def cupon(self, productos=None, **extra):
        datos = dict(origen='manual', descripcion='Premio de prueba', tipo='productos')
        datos['productos'] = productos if productos is not None else [(self.camiseta, 2)]
        datos.update(extra)
        return emitir(self.empresa, self.cuenta, **datos)[0]

    def stock(self, producto):
        return Producto.objects.get(pk=producto.pk).stock

    def rechaza(self, texto, mensaje, empresa=None):
        with self.assertRaises(CuponError) as contexto:
            canjear_en_caja(empresa or self.empresa, texto, self.dueno)
        self.assertEqual(str(contexto.exception), mensaje)

    def auditoria(self, accion):
        return RegistroAuditoria.objects.filter(empresa=self.empresa, accion=accion)


class EmitirTests(Base):
    def test_emitir_es_idempotente_por_origen_id(self):
        primero, creado = emitir(self.empresa, self.cuenta, origen='referido', descripcion='Nivel 1', tipo='productos',
                                 productos=[(self.camiseta, 1)], origen_id='referido:1:1')
        segundo, creado_otra_vez = emitir(self.empresa, self.cuenta, origen='referido', descripcion='Nivel 1',
                                          tipo='productos', productos=[(self.camiseta, 1)], origen_id='referido:1:1')
        self.assertTrue(creado)
        self.assertFalse(creado_otra_vez)
        self.assertEqual(primero.pk, segundo.pk)
        self.assertEqual(Cupon.objects.count(), 1)
        self.assertEqual(primero.productos.count(), 1)

    def test_el_mismo_origen_id_en_otra_empresa_es_otro_cupon(self):
        emitir(self.empresa, self.cuenta, origen='referido', descripcion='N1', tipo='descuento_fijo', valor=5,
               origen_id='referido:1:1')
        emitir(self.otra, self.cuenta_otra, origen='referido', descripcion='N1', tipo='descuento_fijo', valor=5,
               origen_id='referido:1:1')
        self.assertEqual(Cupon.objects.count(), 2)

    def test_sin_origen_id_cada_emision_es_un_cupon_nuevo(self):
        self.assertNotEqual(self.cupon().pk, self.cupon().pk)
        self.assertEqual(Cupon.objects.count(), 2)

    def test_token_y_codigo_se_guardan_cifrados_y_los_hash_son_unicos(self):
        cupon = self.cupon()
        with connection.cursor() as cursor:
            cursor.execute('SELECT token, codigo_corto FROM cupones_cupon WHERE id = %s', [cupon.pk])
            token_crudo, codigo_crudo = cursor.fetchone()
        self.assertTrue(token_crudo.startswith('fernet:'))
        self.assertTrue(codigo_crudo.startswith('fernet:'))
        self.assertNotIn(cupon.token, token_crudo)
        self.assertNotIn(cupon.codigo_corto, codigo_crudo)
        recargado = Cupon.objects.get(pk=cupon.pk)
        self.assertEqual((recargado.token, recargado.codigo_corto), (cupon.token, cupon.codigo_corto))
        otro = self.cupon()
        self.assertNotEqual(cupon.token_hash, otro.token_hash)
        self.assertNotEqual(cupon.codigo_hash, otro.codigo_hash)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Cupon.objects.filter(pk=otro.pk).update(token_hash=cupon.token_hash)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Cupon.objects.filter(pk=otro.pk).update(codigo_hash=cupon.codigo_hash)

    def test_el_codigo_corto_tiene_8_caracteres_sin_los_que_se_confunden(self):
        for _ in range(20):
            codigo = self.cupon().codigo_corto
            self.assertEqual(len(codigo), 8)
            self.assertFalse(set(codigo) & set('01OIL'))

    def test_emitir_valida_y_no_deja_nada_si_rechaza(self):
        casos = [
            ('cuenta de otra tienda', dict(cuenta=self.cuenta_otra), 'La cuenta del cliente no pertenece a esta tienda.'),
            ('sin productos', dict(productos=[]), 'Elige al menos un producto para el cupón.'),
            ('producto de otra tienda', dict(productos=[(self.producto('Ajeno', 1, self.otra), 1)]),
             'Uno de los productos no pertenece a esta tienda.'),
            ('cantidad cero', dict(productos=[(self.camiseta, 0)]), 'La cantidad de cada producto debe ser al menos 1.'),
            ('descuento en cero', dict(tipo='descuento_fijo', valor=0), 'El valor del descuento debe ser mayor que cero.'),
            ('porcentaje sobre 100', dict(tipo='descuento_pct', valor=101),
             'El descuento en porcentaje no puede pasar de 100.'),
            ('tipo inventado', dict(tipo='regalo'), 'Elige un tipo de cupón válido.'),
            ('vigencia absurda', dict(dias=0), 'La vigencia debe estar entre 1 y 3650 días.'),
            ('sin descripción', dict(descripcion='  '), 'Escribe una descripción para el cupón.'),
        ]
        for nombre, cambios, mensaje in casos:
            with self.subTest(nombre):
                datos = dict(origen='manual', descripcion='X', tipo='productos', productos=[(self.camiseta, 1)])
                cuenta = cambios.pop('cuenta', self.cuenta)
                datos.update(cambios)
                with self.assertRaises(CuponError) as contexto:
                    emitir(self.empresa, cuenta, **datos)
                self.assertEqual(str(contexto.exception), mensaje)
        self.assertEqual(Cupon.objects.count(), 0)


class QrTests(Base):
    def test_el_qr_lleva_solo_el_token_firmado_sin_nombres_ni_precios(self):
        cupon = self.cupon()
        payload = cupon.payload_qr
        self.assertEqual(signing.loads(payload, salt=SAL_QR), {'t': cupon.token})
        for dato in ('Camiseta', 'Ana', 'Pérez', 'ana@example.com', '0102030405', '10.00', cupon.codigo_corto):
            self.assertNotIn(dato, payload)

    def test_el_qr_firmado_encuentra_el_cupon_de_su_empresa(self):
        cupon = self.cupon()
        self.assertEqual(buscar_para_canje(self.empresa, cupon.payload_qr).pk, cupon.pk)

    def test_un_qr_alterado_se_rechaza_sin_tocar_nada(self):
        cupon = self.cupon()
        payload = cupon.payload_qr
        alterado = payload[:-3] + ('AAA' if not payload.endswith('AAA') else 'BBB')
        otro_token = signing.dumps({'t': cupon.token}, salt='otra.sal', compress=False)
        sin_firma = signing.b64_encode(b'{"t": "%s"}' % cupon.token.encode()).decode() + ':1abc:firmafalsa'
        for texto in (alterado, otro_token, sin_firma):
            with self.subTest(texto[:20]):
                self.rechaza(texto, servicio.MSG_QR_INVALIDO)
        self.rechaza(payload.replace(':', ';'), NO_ENCONTRADO)  # sin los «:» ya no es un QR firmado
        self.assertEqual(self.stock(self.camiseta), 5)
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'disponible')

    def test_el_qr_de_otra_tienda_no_funciona_aqui(self):
        ajeno = emitir(self.otra, self.cuenta_otra, origen='manual', descripcion='Ajeno', tipo='descuento_fijo',
                       valor=5)[0]
        self.rechaza(ajeno.payload_qr, NO_ENCONTRADO)
        self.assertEqual(Cupon.objects.get(pk=ajeno.pk).estado, 'disponible')


class CanjeEnCajaTests(Base):
    def test_canje_exitoso_descuenta_el_stock_y_deja_constancia(self):
        cupon = self.cupon(productos=[(self.camiseta, 2), (self.gorra, 1)])
        resultado = canjear_en_caja(self.empresa, cupon.payload_qr, self.dueno)
        self.assertEqual(resultado.resumen, 'Entrega al cliente: 2 × Camiseta, 1 × Gorra.')
        cupon.refresh_from_db()
        self.assertEqual((cupon.estado, cupon.canal_canje, cupon.canjeado_por), ('canjeado', 'caja', self.dueno))
        self.assertIsNotNone(cupon.canjeado_en)
        self.assertEqual((self.stock(self.camiseta), self.stock(self.gorra)), (3, 2))
        registro = self.auditoria('cupon_canjeado').get()
        self.assertEqual(registro.usuario, self.dueno)
        self.assertNotIn(cupon.token, str(registro.datos) + registro.descripcion)
        self.assertNotIn(cupon.codigo_corto, str(registro.datos) + registro.descripcion)

    def test_al_llevarse_el_ultimo_el_producto_queda_vendido(self):
        cupon = self.cupon(productos=[(self.gorra, 3)])
        canjear_en_caja(self.empresa, cupon.codigo_corto, self.dueno)
        gorra = Producto.objects.get(pk=self.gorra.pk)
        self.assertEqual((gorra.stock, gorra.estado, gorra.vendido_a), (0, 'vendido', 'Ana Pérez'))

    def test_un_producto_repetido_en_el_cupon_se_suma(self):
        cupon = self.cupon(productos=[(self.camiseta, 3), (self.camiseta, 3)])
        self.rechaza(cupon.codigo_corto, 'No se pudo canjear: no hay stock suficiente de «Camiseta» '
                                         '(el cupón pide 6 y solo hay 5). El cupón sigue disponible.')
        self.assertEqual(self.stock(self.camiseta), 5)

    def test_el_segundo_canje_dice_ya_canjeado_y_no_descuenta_otra_vez(self):
        cupon = self.cupon()
        canjear_en_caja(self.empresa, cupon.codigo_corto, self.dueno)
        canjeado_en = Cupon.objects.get(pk=cupon.pk).canjeado_en
        self.rechaza(cupon.codigo_corto, 'Este cupón ya fue canjeado.')
        self.rechaza(cupon.payload_qr, 'Este cupón ya fue canjeado.')
        self.assertEqual(self.stock(self.camiseta), 3)
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).canjeado_en, canjeado_en)
        self.assertEqual(self.auditoria('cupon_canjeado').count(), 1)

    def test_dos_cajas_a_la_vez_la_segunda_con_datos_viejos_no_descuenta(self):
        """La segunda caja ya había encontrado el cupón «disponible»; al bloquearlo lo ve canjeado."""
        cupon = self.cupon()
        viejo = Cupon.objects.get(pk=cupon.pk)  # lo que vio la segunda caja antes del canje de la primera
        canjear_en_caja(self.empresa, cupon.codigo_corto, self.dueno)
        with mock.patch('cupones.servicio.buscar_para_canje', return_value=viejo):
            self.rechaza(cupon.codigo_corto, 'Este cupón ya fue canjeado.')
        self.assertEqual(self.stock(self.camiseta), 3)

    def test_un_cupon_vencido_se_marca_vencido_y_no_se_canjea(self):
        cupon = self.cupon()
        Cupon.objects.filter(pk=cupon.pk).update(vence_en=timezone.now() - timedelta(minutes=1))
        self.rechaza(cupon.codigo_corto, 'Este cupón está vencido.')
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'vencido')
        self.assertEqual(self.stock(self.camiseta), 5)
        self.assertEqual(self.auditoria('cupon_vencido').count(), 1)
        self.rechaza(cupon.codigo_corto, 'Este cupón está vencido.')

    def test_un_cupon_anulado_no_se_canjea(self):
        cupon = self.cupon()
        anular(self.empresa, cupon.pk, 'Error de captura', self.dueno)
        self.rechaza(cupon.codigo_corto, 'Este cupón fue anulado.')
        self.assertEqual(self.stock(self.camiseta), 5)
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'anulado')

    def test_un_cupon_de_otra_tienda_responde_igual_que_uno_inexistente(self):
        ajeno = emitir(self.otra, self.cuenta_otra, origen='manual', descripcion='Ajeno', tipo='productos',
                       productos=[(self.producto('Ajeno', 4, self.otra), 1)])[0]
        self.rechaza(ajeno.codigo_corto, NO_ENCONTRADO)
        self.rechaza('ZZZZ-ZZZZ', NO_ENCONTRADO)
        self.assertEqual(Cupon.objects.get(pk=ajeno.pk).estado, 'disponible')
        self.assertEqual(Producto.objects.get(empresa=self.otra).stock, 4)
        self.assertEqual(self.auditoria('cupon_canjeado').count(), 0)

    def test_sin_stock_suficiente_no_canjea_nada_avisa_el_producto_y_deja_auditoria(self):
        cupon = self.cupon(productos=[(self.camiseta, 2), (self.gorra, 4)])
        self.rechaza(cupon.codigo_corto, 'No se pudo canjear: no hay stock suficiente de «Gorra» '
                                         '(el cupón pide 4 y solo hay 3). El cupón sigue disponible.')
        self.assertEqual((self.stock(self.camiseta), self.stock(self.gorra)), (5, 3))
        cupon.refresh_from_db()
        self.assertEqual((cupon.estado, cupon.canjeado_en, cupon.canal_canje), ('disponible', None, ''))
        registro = self.auditoria('cupon_canje_rechazado').get()
        self.assertEqual(registro.datos, {'motivo': 'sin_stock', 'producto': 'Gorra', 'pide': 4, 'hay': 3})
        self.assertEqual(self.auditoria('cupon_canjeado').count(), 0)

    def test_producto_agotado_dice_que_esta_agotado(self):
        cupon = self.cupon(productos=[(self.gorra, 1)])
        Producto.objects.filter(pk=self.gorra.pk).update(stock=0, estado='vendido')
        self.rechaza(cupon.codigo_corto, 'No se pudo canjear: no hay stock suficiente de «Gorra» '
                                         '(el cupón pide 1 y está agotado). El cupón sigue disponible.')

    def test_producto_eliminado_no_canjea_y_nombra_el_producto(self):
        cupon = self.cupon(productos=[(self.camiseta, 1), (self.gorra, 1)])
        self.gorra.delete()
        self.rechaza(cupon.codigo_corto, 'No se pudo canjear: el producto «Gorra» ya no existe en el catálogo.')
        self.assertEqual(self.stock(self.camiseta), 5)
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'disponible')
        self.assertEqual(self.auditoria('cupon_canje_rechazado').get().datos,
                         {'motivo': 'producto_eliminado', 'producto': 'Gorra'})

    def test_el_codigo_corto_ignora_mayusculas_espacios_y_guiones(self):
        codigo = self.cupon().codigo_corto
        for texto in (codigo.lower(), f' {codigo[:4]}-{codigo[4:]} ', f'{codigo[:2]} {codigo[2:6]}  {codigo[6:]}'.lower()):
            with self.subTest(texto):
                self.assertEqual(buscar_para_canje(self.empresa, texto).codigo_hash, servicio._hash(codigo))

    def test_los_descuentos_muestran_al_cajero_el_monto_a_aplicar(self):
        fijo = self.cupon(productos=[], tipo='descuento_fijo', valor=Decimal('5'))
        pct = self.cupon(productos=[], tipo='descuento_pct', valor=Decimal('12.5'))
        self.assertEqual(canjear_en_caja(self.empresa, fijo.codigo_corto, self.dueno).resumen,
                         'Aplica un descuento de $5.00 a la compra del cliente.')
        self.assertEqual(canjear_en_caja(self.empresa, pct.codigo_corto, self.dueno).resumen,
                         'Aplica un descuento del 12.50 % a la compra del cliente.')

    def test_texto_basura_se_rechaza_con_un_mensaje_claro_y_nunca_revienta(self):
        for texto in ('', '   ', 'ñandú', '😀😀😀😀😀😀😀😀', 'x' * 5000, 'a:b:c', ':::', '\x00', 'ABCD', "'; DROP TABLE--",
                      '<script>alert(1)</script>', 'ÁÉÍÓÚÑ-ÁÉÍÓ', None):
            with self.subTest(repr(texto)[:20]):
                with self.assertRaises(CuponError) as contexto:
                    canjear_en_caja(self.empresa, texto, self.dueno)
                self.assertIn(str(contexto.exception), (NO_ENCONTRADO, servicio.MSG_QR_INVALIDO))

    def test_anular_solo_cupones_disponibles_de_la_empresa(self):
        cupon = self.cupon()
        with self.assertRaises(CuponError) as contexto:
            anular(self.otra, cupon.pk, 'x', self.dueno_otra)
        self.assertEqual(str(contexto.exception), NO_ENCONTRADO)
        anular(self.empresa, cupon.pk, 'Error de captura', self.dueno)
        cupon.refresh_from_db()
        self.assertEqual((cupon.estado, cupon.anulado_motivo), ('anulado', 'Error de captura'))
        with self.assertRaises(CuponError) as contexto:
            anular(self.empresa, cupon.pk, 'otra vez', self.dueno)
        self.assertEqual(str(contexto.exception), 'Este cupón fue anulado.')
        self.assertEqual(self.auditoria('cupon_anulado').count(), 1)


class ValoresLimiteTests(Base):
    """Revisión nativa de R0b: el redondeo se valida antes de guardar (nunca un 500 ni un cupón de $0)."""

    def test_un_valor_que_redondea_a_cero_o_desborda_se_rechaza(self):
        from .servicio import CuponError
        for valor, mensaje in (('0.004', 'El valor del descuento debe ser mayor que cero.'),
                               ('99999999.999', 'El valor del descuento es demasiado alto.'),
                               ('1e30', 'El valor del descuento es demasiado alto.'),
                               ('-1e30', 'El valor del descuento debe ser mayor que cero.')):
            with self.subTest(valor=valor), self.assertRaisesMessage(CuponError, mensaje):
                emitir(self.empresa, self.cuenta, origen='manual', descripcion='X', tipo='descuento_fijo', valor=valor)
