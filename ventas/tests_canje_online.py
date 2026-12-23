"""Referidos R2b (S9): canje de un cupón de premio en el carrito de la tienda (checkout).

Todo pasa por la vista pública `pedido_crear` (POST) y se mira la respuesta JSON, la base de datos y el estado del
cupón. El servidor valida y canjea el cupón en la MISMA transacción del pedido (`cupones.servicio`).
"""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from cupones import servicio as cupones
from cupones.models import Cupon

from .models import DetalleVenta, RegistroAuditoria, Venta
from .tests_checkout_sesion import datos_minimos
from .tests_checkout_tienda import CLAVE, Base

MSG_INGRESAR = 'Ingresa a tu cuenta para usar un cupón.'
MSG_NO_ENCONTRADO = 'No encontramos ese cupón en esta tienda.'


class CanjeBase(Base):
    def setUp(self):
        super().setUp()
        self.ingresar()

    def cupon(self, cuenta=None, empresa=None, **extra):
        datos = dict(origen='referido', descripcion='Premio de prueba', tipo='descuento_fijo', valor=5, dias=10)
        datos.update(extra)
        empresa = empresa or self.empresa
        return cupones.emitir(empresa, cuenta or self.cuenta, **datos)[0]

    def pedir_con(self, cupon, **extra):
        pk = cupon.pk if hasattr(cupon, 'pk') else cupon
        return self.client.post(self.url, datos_minimos(self, cupon=str(pk), **extra))

    def estado(self, cupon):
        cupon.refresh_from_db()
        return (cupon.estado, cupon.canal_canje, cupon.venta_id)

    def assertRechazo(self, respuesta, mensaje, cupon=None, status=400):
        self.assertEqual(respuesta.status_code, status, respuesta.content[:300])
        cuerpo = respuesta.json()
        self.assertFalse(cuerpo['ok'])
        self.assertEqual(cuerpo['errores']['cupon'], [mensaje])
        self.assertFalse(Venta.objects.exists())
        if cupon is not None:
            self.assertEqual(self.estado(cupon), ('disponible', '', None))


class DescuentoPorTipoTests(CanjeBase):
    def test_descuento_fijo_se_resta_del_subtotal_y_el_cupon_queda_canjeado_en_linea(self):
        cupon = self.cupon(valor=5)
        respuesta = self.pedir_con(cupon)
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get()
        self.assertEqual((venta.subtotal, venta.descuento), (Decimal('20.00'), Decimal('5.00')))
        base = Decimal('15.00')
        iva = (base * venta.porcentaje_iva / 100).quantize(Decimal('0.01'))
        self.assertEqual(venta.total, base + iva)
        cupon.refresh_from_db()
        self.assertEqual((cupon.estado, cupon.canal_canje, cupon.venta_id), ('canjeado', 'online', venta.pk))
        self.assertIsNotNone(cupon.canjeado_en)
        self.assertIsNone(cupon.canjeado_por)

    def test_descuento_en_porcentaje_se_calcula_sobre_el_subtotal(self):
        cupon = self.cupon(tipo='descuento_pct', valor=10)
        self.assertEqual(self.pedir_con(cupon).status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual((venta.subtotal, venta.descuento), (Decimal('20.00'), Decimal('2.00')))
        self.assertEqual(self.estado(cupon), ('canjeado', 'online', venta.pk))

    def test_un_descuento_fijo_mayor_que_el_subtotal_nunca_deja_el_total_negativo(self):
        cupon = self.cupon(valor=500)
        self.assertEqual(self.pedir_con(cupon).status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual((venta.descuento, venta.total), (Decimal('20.00'), Decimal('0.00')))

    def test_cupon_de_productos_agrega_los_productos_sin_costo_y_el_total_no_cambia(self):
        cupon = self.cupon(tipo='productos', valor=0, productos=[(self.pan, 1)])
        self.assertEqual(self.pedir_con(cupon).status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual(venta.detalles.count(), 3)
        self.assertEqual(sorted(venta.detalles.values_list('precio_unitario', flat=True)),
                         [Decimal('0.00'), Decimal('10.00'), Decimal('10.00')])
        self.assertEqual((venta.subtotal, venta.descuento), (Decimal('20.00'), Decimal('0.00')))
        self.assertEqual(self.estado(cupon), ('canjeado', 'online', venta.pk))

    def test_cupon_de_productos_sin_stock_suficiente_no_crea_el_pedido_ni_gasta_el_cupon(self):
        cupon = self.cupon(tipo='productos', valor=0, productos=[(self.pan, 9)])
        respuesta = self.pedir_con(cupon)  # 2 del carrito + 9 del cupón > 10 de stock
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('productos', respuesta.json()['errores'])
        self.assertFalse(Venta.objects.exists())
        self.assertEqual(self.estado(cupon), ('disponible', '', None))

    def test_cupon_de_productos_con_un_producto_borrado_se_rechaza_con_mensaje(self):
        cupon = self.cupon(tipo='productos', valor=0, productos=[(self.pan, 1)])
        cupon.productos.update(producto=None)
        self.assertRechazo(self.pedir_con(cupon),
                           'El producto «Pan» de tu cupón ya no existe en el catálogo.', cupon)

    def test_el_pedido_y_el_panel_muestran_el_descuento_y_el_cupon(self):
        cupon = self.cupon(valor=5, descripcion='Premio Amigo Fiel')
        cuerpo = self.pedir_con(cupon).json()
        venta = Venta.objects.get()
        self.assertEqual(sorted(cuerpo), ['estado', 'numero', 'ok', 'url'])
        pagina = self.client.get(cuerpo['url'])
        self.assertContains(pagina, 'Descuento')
        self.assertContains(pagina, '-$5.00')
        self.assertContains(pagina, 'Premio Amigo Fiel')
        self.assertIn('Premio Amigo Fiel', venta.notas)
        self.assertIn('Cupón aplicado', venta.notas)

    def test_la_auditoria_del_canje_no_lleva_token_ni_codigo(self):
        cupon = self.cupon(valor=5)
        self.pedir_con(cupon)
        registro = RegistroAuditoria.objects.get(empresa=self.empresa, accion='cupon_canjeado')
        self.assertEqual(registro.datos['canal'], 'online')
        self.assertNotIn(cupon.token, str(registro.datos) + registro.descripcion)
        self.assertNotIn(cupon.codigo_corto, str(registro.datos) + registro.descripcion)


class RechazosTests(CanjeBase):
    def test_el_cupon_de_otro_cliente_de_la_misma_tienda_se_rechaza(self):
        otra = crear_cuenta(self.empresa, 'Luis Mora', '0987654321', 'luis@example.com', CLAVE)
        cupon = self.cupon(cuenta=otra)
        self.assertRechazo(self.pedir_con(cupon), MSG_NO_ENCONTRADO, cupon)

    def test_el_cupon_de_otra_empresa_se_rechaza(self):
        ajena = crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE)
        cupon = self.cupon(cuenta=ajena, empresa=self.otra)
        self.assertRechazo(self.pedir_con(cupon), MSG_NO_ENCONTRADO, cupon)

    def test_un_cupon_ya_canjeado_se_rechaza(self):
        cupon = self.cupon()
        Cupon.objects.filter(pk=cupon.pk).update(estado='canjeado', canal_canje='caja')
        respuesta = self.pedir_con(cupon)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(respuesta.json()['errores']['cupon'], ['Este cupón ya fue canjeado.'])
        self.assertFalse(Venta.objects.exists())

    def test_un_cupon_anulado_se_rechaza(self):
        cupon = self.cupon()
        Cupon.objects.filter(pk=cupon.pk).update(estado='anulado')
        respuesta = self.pedir_con(cupon)
        self.assertEqual(respuesta.json()['errores']['cupon'], ['Este cupón fue anulado.'])
        self.assertFalse(Venta.objects.exists())

    def test_un_cupon_vencido_se_rechaza_este_marcado_o_no(self):
        pasado = timezone.now() - timedelta(days=1)
        marcado = self.cupon(origen_id='a')
        sin_marcar = self.cupon(origen_id='b')
        Cupon.objects.filter(pk=marcado.pk).update(estado='vencido', vence_en=pasado)
        Cupon.objects.filter(pk=sin_marcar.pk).update(vence_en=pasado)
        self.assertEqual(self.pedir_con(marcado).json()['errores']['cupon'], ['Este cupón está vencido.'])
        self.assertEqual(self.pedir_con(sin_marcar).json()['errores']['cupon'], ['Este cupón está vencido.'])
        self.assertFalse(Venta.objects.exists())
        sin_marcar.refresh_from_db()
        self.assertEqual(sin_marcar.estado, 'disponible')
        self.assertIsNone(sin_marcar.venta_id)

    def test_un_invitado_sin_sesion_no_puede_usar_un_cupon(self):
        cupon = self.cupon()
        self.client.cookies.clear()
        respuesta = self.client.post(self.url, self.datos(cupon=str(cupon.pk)))
        self.assertRechazo(respuesta, MSG_INGRESAR, cupon)

    def test_un_identificador_inexistente_o_basura_se_rechaza_igual(self):
        for crudo in ('999999', 'abc', '-1', '1' * 30, '²'):
            with self.subTest(crudo=crudo):
                self.assertRechazo(self.pedir_con(crudo), MSG_NO_ENCONTRADO)

    def test_otro_error_del_pedido_deja_el_cupon_intacto(self):
        cupon = self.cupon()
        respuesta = self.client.post(self.url, datos_minimos(self, cupon=str(cupon.pk), metodo_pago='otro'))
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Venta.objects.exists())
        self.assertEqual(self.estado(cupon), ('disponible', '', None))

    def test_si_algo_falla_despues_de_canjear_el_pedido_y_el_cupon_se_deshacen_juntos(self):
        cupon = self.cupon()
        self.client.raise_request_exception = False
        with mock.patch('cupones.servicio.auditar', side_effect=RuntimeError('falla')):
            respuesta = self.pedir_con(cupon)
        self.assertEqual(respuesta.status_code, 500)
        self.assertFalse(Venta.objects.exists())
        self.assertEqual(self.estado(cupon), ('disponible', '', None))


class UnSoloCanjeTests(CanjeBase):
    def test_el_mismo_envio_repetido_con_la_misma_clave_no_canjea_dos_veces(self):
        cupon = self.cupon()
        clave = str(uuid.uuid4())
        primero = self.pedir_con(cupon, clave_envio=clave)
        segundo = self.pedir_con(cupon, clave_envio=clave)
        self.assertEqual((primero.status_code, segundo.status_code), (201, 200))
        self.assertEqual(primero.json()['numero'], segundo.json()['numero'])
        self.assertEqual(Venta.objects.count(), 1)
        self.assertEqual(RegistroAuditoria.objects.filter(accion='cupon_canjeado').count(), 1)
        self.assertEqual(Venta.objects.get().descuento, Decimal('5.00'))

    def test_dos_envios_a_la_vez_con_la_misma_clave_devuelven_el_pedido_ya_creado(self):
        """El segundo pasó la revisión de la clave antes de que el primero confirmara: ve el cupón gastado."""
        cupon = self.cupon()
        clave = str(uuid.uuid4())
        primero = self.pedir_con(cupon, clave_envio=clave)
        with mock.patch('ventas.views_pedidos._pedido_con_clave', side_effect=[None, Venta.objects.get()]):
            segundo = self.pedir_con(cupon, clave_envio=clave)
        self.assertEqual((primero.status_code, segundo.status_code), (201, 200))
        self.assertEqual(Venta.objects.count(), 1)
        self.assertEqual(RegistroAuditoria.objects.filter(accion='cupon_canjeado').count(), 1)

    def test_otro_pedido_con_otra_clave_no_puede_reusar_el_cupon(self):
        cupon = self.cupon()
        self.assertEqual(self.pedir_con(cupon, clave_envio=str(uuid.uuid4())).status_code, 201)
        segundo = self.pedir_con(cupon, clave_envio=str(uuid.uuid4()))
        self.assertEqual(segundo.status_code, 400)
        self.assertEqual(segundo.json()['errores']['cupon'], ['Este cupón ya fue canjeado.'])
        self.assertEqual(Venta.objects.count(), 1)

    def test_sin_cupon_el_pedido_sale_igual_y_no_toca_los_cupones_disponibles(self):
        cupon = self.cupon()
        respuesta = self.client.post(self.url, datos_minimos(self))
        self.assertEqual(respuesta.status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual((venta.descuento, venta.notas), (Decimal('0.00'), ''))
        self.assertEqual(self.estado(cupon), ('disponible', '', None))
        self.assertEqual(DetalleVenta.objects.filter(venta=venta).count(), 2)

    def test_un_cupon_vacio_se_ignora_como_si_no_se_hubiera_enviado(self):
        self.cupon()
        self.assertEqual(self.client.post(self.url, datos_minimos(self, cupon='')).status_code, 201)
        self.assertEqual(Venta.objects.get().descuento, Decimal('0.00'))


class CheckoutUITests(CanjeBase):
    def pagina(self):
        return self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))

    def test_con_sesion_el_checkout_ofrece_solo_los_cupones_disponibles_propios(self):
        propio = self.cupon(descripcion='Mi premio propio', origen_id='1')
        gastado = self.cupon(descripcion='Premio gastado', origen_id='2')
        vencido = self.cupon(descripcion='Premio vencido', origen_id='3')
        Cupon.objects.filter(pk=gastado.pk).update(estado='canjeado')
        Cupon.objects.filter(pk=vencido.pk).update(vence_en=timezone.now() - timedelta(days=1))
        otra = crear_cuenta(self.empresa, 'Luis Mora', '0987654321', 'luis@example.com', CLAVE)
        self.cupon(cuenta=otra, descripcion='Premio de Luis', origen_id='4')
        ajena = crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE)
        self.cupon(cuenta=ajena, empresa=self.otra, descripcion='Premio de otra tienda', origen_id='5')
        pagina = self.pagina()
        self.assertContains(pagina, 'name="cupon"')
        self.assertContains(pagina, 'Mi premio propio')
        self.assertContains(pagina, f'value="{propio.pk}"')
        for ajeno in ('Premio gastado', 'Premio vencido', 'Premio de Luis', 'Premio de otra tienda'):
            self.assertNotContains(pagina, ajeno)

    def test_sin_cupones_disponibles_no_se_dibuja_el_selector(self):
        self.assertNotContains(self.pagina(), 'name="cupon"')

    def test_un_invitado_no_ve_cupones(self):
        self.cupon(descripcion='Mi premio propio')
        self.client.cookies.clear()
        pagina = self.pagina()
        self.assertNotContains(pagina, 'name="cupon"')
        self.assertNotContains(pagina, 'Mi premio propio')
