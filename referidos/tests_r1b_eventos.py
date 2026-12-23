"""Referidos R1b (S6, S12): los eventos que cuentan (verificar la cuenta y la primera compra) y su gancho en el sistema.

- Verificación: `clientes.verificacion.verificar`. Compra: pedido confirmado (`aplicar_accion_pedido`) y venta de
  mostrador completada; si esa venta se anula o el pedido se cancela, deja de contar.
- Un fallo de referidos nunca rompe la verificación, la confirmación ni la venta.
"""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.cache import caches
from django.urls import reverse
from django.utils import timezone

from clientes import verificacion
from clientes.models import Cliente, CuentaCliente
from cupones.models import Cupon
from productos.models import Producto
from ventas.models import ConfiguracionFactura, DetalleVenta, Venta
from ventas.pedidos import aplicar_accion_pedido

from . import servicio
from .models import Referido
from .tests_r1b import Base


class BaseEventos(Base):
    def setUp(self):
        super().setUp()
        caches['ratelimit'].clear()
        ConfiguracionFactura.objects.create(empresa=self.empresa, porcentaje_iva=Decimal('15.00'),
                                            texto_consumidor_final='CONSUMIDOR FINAL',
                                            id_consumidor_final='9999999999')
        self.programa(self.nivel(nombre='Compra', evento='primera_compra', cantidad=1),
                      self.nivel(nombre='Verifica', evento='verificacion', cantidad=1),
                      dias_liberacion=0)
        self.referido = self.referir()
        self.cuenta_referido = self.referido.referido
        self.client.force_login(self.dueno)
        parche = mock.patch('ventas.factura_correo.enviar_correo_saas', return_value=1)  # sin SMTP real
        parche.start()
        self.addCleanup(parche.stop)

    def pedido(self, cuenta=None, empresa=None, producto=None):
        """Un pedido de la tienda por cobrar en efectivo (retiro) de la cuenta; se confirma con `confirmar`."""
        cuenta = cuenta or self.cuenta_referido
        empresa = empresa or cuenta.empresa
        producto = producto or self.camiseta
        cliente, _ = Cliente.objects.get_or_create(ruc_cedula=cuenta.cedula, defaults={'nombre': cuenta.nombre})
        cliente.empresas.add(empresa)
        venta = Venta.objects.create(empresa=empresa, cliente=cliente, canal='tienda', estado='pendiente_pago',
                                     metodo_pago='efectivo', tipo_entrega='retiro', ruc_cliente=cuenta.cedula,
                                     nombre_cliente=cuenta.nombre, cuenta_cliente=cuenta)
        DetalleVenta.objects.create(venta=venta, producto=producto, precio_unitario=Decimal('10'))
        venta.calcular_total()
        return venta

    def confirmar(self, venta):
        with self.captureOnCommitCallbacks(execute=True):
            aplicar_accion_pedido(venta.empresa, venta.pk, 'aceptar_efectivo', self.dueno,
                                  estado_actual='pendiente_pago')
        return Venta.objects.get(pk=venta.pk)

    def cancelar(self, venta):
        with self.captureOnCommitCallbacks(execute=True):
            aplicar_accion_pedido(venta.empresa, venta.pk, 'cancelar', self.dueno, estado_actual=venta.estado)
        return Venta.objects.get(pk=venta.pk)

    def vender(self, cuenta=None, **extra):
        """Venta de mostrador a un cliente identificado con la cédula de la cuenta."""
        cuenta = cuenta or self.cuenta_referido
        cliente, _ = Cliente.objects.get_or_create(ruc_cedula=cuenta.cedula, defaults={'nombre': cuenta.nombre})
        cliente.empresas.add(cuenta.empresa)
        datos = {'cliente_id': str(cliente.pk), 'productos': [str(self.camiseta.pk)], 'descuento': '0', 'envio': '0',
                 'otros_gastos': '0', 'descripcion_otros': '', 'notas': '', 'metodo_pago': 'efectivo',
                 'ruc_cliente': '', **extra}
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse('crear_venta'), datos)
        self.assertEqual(respuesta.status_code, 302, getattr(respuesta, 'content', b'')[:300])
        return Venta.objects.filter(empresa=cuenta.empresa, cliente=cliente).latest('pk')

    def anular(self, venta):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse('anular_venta', args=[venta.pk]))

    def estado_referido(self):
        return Referido.objects.get(pk=self.referido.pk)


class VerificacionTests(BaseEventos):
    def verificar(self, cuenta=None):
        cuenta = cuenta or CuentaCliente.objects.get(pk=self.cuenta_referido.pk)
        with mock.patch('clientes.verificacion.enviar_transaccional', return_value=True):
            verificacion.enviar_codigo(cuenta, cuenta.email)
        cuenta.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            return verificacion.verificar(cuenta, cuenta.codigo_verificacion)

    def test_verificar_el_correo_marca_al_referido_y_emite_el_premio_de_su_referidor(self):
        self.assertTrue(self.verificar())
        referido = self.estado_referido()
        self.assertIsNotNone(referido.verificado_en)
        cupon = Cupon.objects.get(cuenta=self.referidor, origen='referido')
        self.assertEqual(cupon.reglas['nivel']['nombre'], 'Verifica')
        self.assertEqual(self.auditoria('referido_verificado').count(), 1)

    def test_verificar_otra_vez_no_cambia_la_fecha_ni_duplica(self):
        self.verificar()
        primera = self.estado_referido().verificado_en
        self.assertTrue(self.verificar())
        self.assertEqual(self.estado_referido().verificado_en, primera)
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor).count(), 1)
        self.assertEqual(self.auditoria('referido_verificado').count(), 1)

    def test_un_codigo_incorrecto_no_cuenta(self):
        cuenta = CuentaCliente.objects.get(pk=self.cuenta_referido.pk)
        with mock.patch('clientes.verificacion.enviar_transaccional', return_value=True):
            verificacion.enviar_codigo(cuenta, cuenta.email)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(verificacion.verificar(cuenta, '000000'))
        self.assertIsNone(self.estado_referido().verificado_en)
        self.assertEqual(Cupon.objects.count(), 0)

    def test_con_dias_de_liberacion_se_registra_pero_aun_no_se_emite(self):
        self.programa(self.nivel(evento='verificacion', cantidad=1), activar=False, dias_liberacion=2)
        self.assertTrue(self.verificar())
        self.assertIsNotNone(self.estado_referido().verificado_en)
        self.assertEqual(Cupon.objects.count(), 0)
        Referido.objects.filter(pk=self.referido.pk).update(verificado_en=timezone.now() - timedelta(days=3))
        self.assertEqual(len(servicio.evaluar(self.referidor)), 1)

    def test_una_cuenta_que_no_es_referido_verifica_sin_efectos(self):
        suelta = self.cuenta('Suelta')
        self.assertTrue(self.verificar(suelta))
        self.assertEqual(Referido.objects.filter(verificado_en__isnull=False).count(), 0)
        self.assertEqual(Cupon.objects.count(), 0)

    def test_un_fallo_de_referidos_no_rompe_la_verificacion(self):
        with mock.patch('referidos.servicio.auditar', side_effect=RuntimeError('boom')), \
                self.assertLogs('referidos.servicio', 'ERROR'):
            self.assertTrue(self.verificar())
        self.assertIsNotNone(CuentaCliente.objects.get(pk=self.cuenta_referido.pk).email_verificado_en)

    def test_la_verificacion_en_otra_empresa_no_toca_a_este_referido(self):
        ajena = self.cuenta('Ajena', empresa=self.otra)
        self.assertTrue(self.verificar(ajena))
        self.assertIsNone(self.estado_referido().verificado_en)

    def test_un_referido_en_revision_registra_pero_no_cuenta(self):
        Referido.objects.filter(pk=self.referido.pk).update(estado='en_revision')
        self.assertTrue(self.verificar())
        self.assertIsNotNone(self.estado_referido().verificado_en)
        self.assertEqual(Cupon.objects.count(), 0)


class CompraPorPedidoTests(BaseEventos):
    def test_confirmar_el_pedido_cuenta_la_primera_compra_y_emite(self):
        venta = self.confirmar(self.pedido())
        self.assertEqual(venta.estado, 'en_preparacion')
        referido = self.estado_referido()
        self.assertEqual(referido.primera_compra_venta, venta)
        self.assertIsNotNone(referido.primera_compra_en)
        cupon = Cupon.objects.get(cuenta=self.referidor, origen='referido')
        self.assertEqual(cupon.reglas['nivel']['nombre'], 'Compra')
        self.assertEqual(self.auditoria('referido_primera_compra').count(), 1)

    def test_un_pedido_sin_confirmar_no_cuenta(self):
        self.pedido()
        self.assertIsNone(self.estado_referido().primera_compra_venta)
        self.assertEqual(Cupon.objects.count(), 0)

    def test_el_segundo_pedido_no_cambia_la_primera_compra(self):
        primera = self.confirmar(self.pedido())
        self.confirmar(self.pedido())
        self.assertEqual(self.estado_referido().primera_compra_venta, primera)
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor).count(), 1)
        self.assertEqual(self.auditoria('referido_primera_compra').count(), 1)

    def test_cancelar_el_pedido_deja_de_contar(self):
        venta = self.confirmar(self.pedido())
        self.cancelar(venta)
        referido = self.estado_referido()
        self.assertEqual((referido.primera_compra_venta, referido.primera_compra_en), (None, None))
        self.assertEqual(self.auditoria('referido_compra_anulada').count(), 1)

    def test_cancelado_antes_de_emitir_no_se_emite_el_premio_de_compra(self):
        # Se confirma sin permitir que la emisión corra, y se cancela.
        venta = self.pedido()
        with self.captureOnCommitCallbacks(execute=False):
            aplicar_accion_pedido(venta.empresa, venta.pk, 'aceptar_efectivo', self.dueno,
                                  estado_actual='pendiente_pago')
        self.cancelar(Venta.objects.get(pk=venta.pk))
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(Cupon.objects.count(), 0)

    def test_si_se_cancela_otra_venta_no_se_toca_la_primera_compra(self):
        primera = self.confirmar(self.pedido())
        segunda = self.confirmar(self.pedido())
        self.cancelar(segunda)
        self.assertEqual(self.estado_referido().primera_compra_venta, primera)

    def test_el_pedido_de_alguien_que_no_es_referido_no_cuenta(self):
        suelta = self.cuenta('Suelta')
        self.confirmar(self.pedido(suelta))
        self.assertEqual(Referido.objects.filter(primera_compra_venta__isnull=False).count(), 0)
        self.assertEqual(Cupon.objects.count(), 0)

    def test_la_misma_cedula_en_otra_empresa_no_cuenta(self):
        gorra = Producto.objects.create(empresa=self.otra, nombre='Gorra', precio=Decimal('5'), stock=9,
                                        estado='disponible')
        venta = self.pedido(self.cuenta_referido, empresa=self.otra, producto=gorra)  # la cédula del referido, en otra tienda
        self.confirmar(venta)
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'en_preparacion')
        self.assertIsNone(self.estado_referido().primera_compra_venta)
        self.assertEqual(Cupon.objects.count(), 0)

    def test_un_fallo_de_referidos_no_rompe_la_confirmacion(self):
        venta = self.pedido()
        with mock.patch('referidos.servicio.cuenta_de_la_venta', side_effect=RuntimeError('boom')), \
                self.assertLogs('referidos.servicio', 'ERROR'):
            confirmada = self.confirmar(venta)
        self.assertEqual(confirmada.estado, 'en_preparacion')
        self.camiseta.refresh_from_db()
        self.assertEqual(self.camiseta.stock, 49)


class CompraEnMostradorTests(BaseEventos):
    def test_la_venta_de_mostrador_con_su_cedula_cuenta_la_primera_compra(self):
        venta = self.vender()
        self.assertEqual(venta.estado, 'completada')
        self.assertEqual(self.estado_referido().primera_compra_venta, venta)
        self.assertEqual(Cupon.objects.get(cuenta=self.referidor, origen='referido').reglas['nivel']['nombre'],
                         'Compra')

    def test_pedido_y_mostrador_de_la_misma_persona_cuentan_una_sola_vez(self):
        pedido = self.confirmar(self.pedido())
        self.vender()
        self.assertEqual(self.estado_referido().primera_compra_venta, pedido)
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor).count(), 1)

    def test_anular_la_venta_de_mostrador_deja_de_contar(self):
        venta = self.vender()
        self.anular(venta)
        referido = self.estado_referido()
        self.assertEqual((referido.primera_compra_venta, referido.primera_compra_en), (None, None))
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'anulada')

    def test_la_venta_a_consumidor_final_no_cuenta(self):
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse('crear_venta'), {
                'factura_sin_datos': '1', 'productos': [str(self.camiseta.pk)], 'descuento': '0', 'envio': '0',
                'otros_gastos': '0', 'metodo_pago': 'efectivo', 'descripcion_otros': '', 'notas': ''})
        self.assertEqual(respuesta.status_code, 302)
        self.assertIsNone(self.estado_referido().primera_compra_venta)

    def test_un_cliente_sin_cuenta_en_la_tienda_no_rompe_nada(self):
        cliente = Cliente.objects.create(nombre='Sin cuenta', ruc_cedula='0777777770')
        cliente.empresas.add(self.empresa)
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse('crear_venta'), {
                'cliente_id': str(cliente.pk), 'productos': [str(self.camiseta.pk)], 'descuento': '0', 'envio': '0',
                'otros_gastos': '0', 'metodo_pago': 'efectivo', 'descripcion_otros': '', 'notas': ''})
        self.assertEqual(respuesta.status_code, 302)
        self.assertIsNone(self.estado_referido().primera_compra_venta)

    def test_un_fallo_de_referidos_no_rompe_la_venta_ni_la_anulacion(self):
        with mock.patch('referidos.servicio.cuenta_de_la_venta', side_effect=RuntimeError('boom')), \
                self.assertLogs('referidos.servicio', 'ERROR'):
            venta = self.vender()
        self.assertEqual(venta.estado, 'completada')
        self.camiseta.refresh_from_db()
        self.assertEqual(self.camiseta.stock, 49)
        with mock.patch('referidos.servicio.Referido.objects') as falso, self.assertLogs('referidos.servicio', 'ERROR'):
            falso.select_for_update.side_effect = RuntimeError('boom')
            self.anular(venta)
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'anulada')

    def test_el_limite_mensual_del_nivel_cuenta_por_la_meta_y_no_por_el_id_del_nivel(self):
        from .configuracion import guardar_configuracion
        self.programa(self.nivel(nombre='Compra', evento='primera_compra', cantidad=1, limite_mes=1),
                      activar=False, dias_liberacion=0)
        self.vender()
        self.assertEqual(Cupon.objects.filter(origen='referido').count(), 1)
        # El dueño guarda las reglas otra vez: los niveles se reemplazan y nacen con otro id.
        guardar_configuracion(self.empresa, [self.nivel(nombre='Compra', evento='primera_compra', cantidad=1,
                                                        limite_mes=1, tipo_premio='descuento_fijo', valor='3',
                                                        productos=[])])
        otro = self.cuenta('Otro referidor')
        self.referir(otro, verificado_hace_dias=5, compra=True)
        self.assertEqual(servicio.evaluar(otro), [])
        self.assertEqual(Cupon.objects.filter(origen='referido').count(), 1)
