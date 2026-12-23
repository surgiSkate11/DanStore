"""Referidos R2d (L16): el cupón de premio vuelve al cliente cuando se cancela el pedido en el que lo usó.

Decisión del dueño: «Si el negocio anula un pedido en el que el cliente usó un cupón de premio … Se le devuelve al
cliente». Se prueba por las dos vías de cancelar (panel del negocio y página del pedido del cliente).
"""
from datetime import timedelta
from unittest import mock

from django.core.cache import caches
from django.urls import reverse

from clientes.cuentas import crear_cuenta
from cupones import servicio as cupones
from cupones.models import Cupon

from .models import RegistroAuditoria, Venta
from .pedidos import AccionRechazada, aplicar_accion_pedido
from .tests_canje_online import CanjeBase
from .tests_checkout_tienda import CLAVE
from .tests_pedido_publico import IP


class DevolucionBase(CanjeBase):
    def setUp(self):
        super().setUp()
        caches['ratelimit'].clear()

    def pedido_con(self, cupon):
        self.assertEqual(self.pedir_con(cupon).status_code, 201)
        return Venta.objects.order_by('-pk').first()

    def cancelar_como_dueno(self, venta):
        venta.refresh_from_db()
        return aplicar_accion_pedido(venta.empresa, venta.pk, 'cancelar', self.dueno, estado_actual=venta.estado)

    def cancelar_como_cliente(self, venta, motivo=''):
        url = reverse('pedido_cancelar_cliente', args=[venta.empresa.slug, venta.token])
        return self.client.post(url, {'motivo': motivo}, REMOTE_ADDR=IP)

    def estado_cupon(self, cupon):
        cupon.refresh_from_db()
        return (cupon.estado, cupon.canal_canje, cupon.venta_id, cupon.canjeado_en)


class DevolverAlCancelarTests(DevolucionBase):
    def test_el_dueno_cancela_y_el_cupon_vuelve_disponible_con_su_vencimiento_original(self):
        cupon = self.cupon(valor=5)
        vence = cupon.vence_en
        venta = self.pedido_con(cupon)
        self.assertEqual(self.estado_cupon(cupon)[0], 'canjeado')
        self.cancelar_como_dueno(venta)
        self.assertEqual(self.estado_cupon(cupon), ('disponible', '', None, None))
        self.assertEqual(cupon.vence_en, vence)
        self.assertEqual(Venta.objects.get().estado, 'anulada')

    def test_el_cliente_cancela_y_el_cupon_vuelve_disponible(self):
        cupon = self.cupon(valor=5)
        vence = cupon.vence_en
        venta = self.pedido_con(cupon)
        self.assertEqual(self.cancelar_como_cliente(venta).status_code, 302)
        self.assertEqual(Venta.objects.get().estado, 'anulada')
        self.assertEqual(self.estado_cupon(cupon), ('disponible', '', None, None))
        self.assertEqual(cupon.vence_en, vence)

    def test_el_cupon_devuelto_se_puede_usar_en_otro_pedido(self):
        cupon = self.cupon(valor=5)
        self.cancelar_como_dueno(self.pedido_con(cupon))
        segundo = self.pedir_con(cupon, clave_envio='otro-envio')
        self.assertEqual(segundo.status_code, 201, segundo.content[:300])
        self.assertEqual(self.estado_cupon(cupon)[:2], ('canjeado', 'online'))

    def test_si_ya_vencio_pasa_a_vencido_y_no_a_disponible(self):
        cupon = self.cupon(valor=5, dias=2)
        venta = self.pedido_con(cupon)
        despues = cupon.vence_en + timedelta(hours=1)
        with mock.patch('django.utils.timezone.now', return_value=despues):
            self.cancelar_como_dueno(venta)
        cupon.refresh_from_db()
        self.assertEqual((cupon.estado, cupon.canal_canje, cupon.venta_id), ('vencido', '', None))

    def test_cancelar_dos_veces_no_duplica_nada(self):
        cupon = self.cupon(valor=5)
        venta = self.pedido_con(cupon)
        self.cancelar_como_dueno(venta)
        self.cancelar_como_cliente(venta)  # ya anulado: no cambia nada
        self.assertEqual(self.estado_cupon(cupon), ('disponible', '', None, None))
        self.assertEqual(Cupon.objects.count(), 1)
        self.assertEqual(RegistroAuditoria.objects.filter(accion='cupon_devuelto').count(), 1)

    def test_la_devolucion_directa_es_idempotente(self):
        cupon = self.cupon(valor=5)
        venta = self.pedido_con(cupon)
        Venta.objects.filter(pk=venta.pk).update(estado='anulada')
        self.assertEqual(cupones.devolver_por_pedido(venta), 1)
        self.assertEqual(cupones.devolver_por_pedido(venta), 0)
        self.assertEqual(RegistroAuditoria.objects.filter(accion='cupon_devuelto').count(), 1)
        self.assertEqual(self.estado_cupon(cupon)[0], 'disponible')

    def test_un_pedido_sin_cupon_se_cancela_igual_y_no_audita_devolucion(self):
        self.assertEqual(self.pedir().status_code, 201)
        venta = Venta.objects.get()
        self.cancelar_como_dueno(venta)
        self.assertEqual(Venta.objects.get().estado, 'anulada')
        self.assertFalse(RegistroAuditoria.objects.filter(accion='cupon_devuelto').exists())

    def test_cancelar_un_pedido_en_camino_con_cupon_tambien_lo_devuelve(self):
        cupon = self.cupon(valor=5)
        venta = self.pedido_con(cupon)
        Venta.objects.filter(pk=venta.pk).update(estado='en_camino')
        self.cancelar_como_dueno(venta)
        self.assertEqual(self.estado_cupon(cupon)[0], 'disponible')

    def test_un_pedido_entregado_no_se_cancela_y_el_cupon_sigue_canjeado(self):
        cupon = self.cupon(valor=5)
        venta = self.pedido_con(cupon)
        Venta.objects.filter(pk=venta.pk).update(estado='completada')
        with self.assertRaises(AccionRechazada):
            self.cancelar_como_dueno(venta)
        self.assertEqual(self.estado_cupon(cupon)[:3], ('canjeado', 'online', venta.pk))


class AlcanceTests(DevolucionBase):
    def test_un_cupon_de_otra_empresa_no_se_toca(self):
        ajena = crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE)
        ajeno = self.cupon(cuenta=ajena, empresa=self.otra)
        propio = self.cupon(valor=5)
        venta = self.pedido_con(propio)
        # Aunque apuntara a este pedido por error, es de otra empresa: no se devuelve.
        Cupon.objects.filter(pk=ajeno.pk).update(estado='canjeado', canal_canje='online', venta=venta)
        self.cancelar_como_dueno(venta)
        self.assertEqual(self.estado_cupon(propio)[0], 'disponible')
        self.assertEqual(self.estado_cupon(ajeno)[:3], ('canjeado', 'online', venta.pk))

    def test_un_cupon_de_otro_pedido_no_se_toca(self):
        uno, dos = self.cupon(valor=5), self.cupon(valor=3)
        primero = self.pedido_con(uno)
        segundo = self.pedido_con(dos)
        self.cancelar_como_dueno(primero)
        self.assertEqual(self.estado_cupon(uno)[0], 'disponible')
        self.assertEqual(self.estado_cupon(dos)[:3], ('canjeado', 'online', segundo.pk))

    def test_un_cupon_canjeado_en_caja_nunca_se_devuelve(self):
        cupon = self.cupon(valor=5)
        venta = self.pedido_con(cupon)
        caja = self.cupon(valor=7, descripcion='Premio de caja')
        Cupon.objects.filter(pk=caja.pk).update(estado='canjeado', canal_canje='caja', venta=venta)
        sin_venta = self.cupon(valor=9, descripcion='Otro de caja')
        Cupon.objects.filter(pk=sin_venta.pk).update(estado='canjeado', canal_canje='caja')
        self.cancelar_como_dueno(venta)
        self.assertEqual(self.estado_cupon(cupon)[0], 'disponible')
        self.assertEqual(self.estado_cupon(caja)[:3], ('canjeado', 'caja', venta.pk))
        self.assertEqual(self.estado_cupon(sin_venta)[0], 'canjeado')

    def test_un_cupon_anulado_por_el_negocio_no_resucita(self):
        cupon = self.cupon(valor=5)
        venta = self.pedido_con(cupon)
        Cupon.objects.filter(pk=cupon.pk).update(estado='anulado')
        self.cancelar_como_dueno(venta)
        self.assertEqual(self.estado_cupon(cupon)[0], 'anulado')


class AuditoriaTests(DevolucionBase):
    def test_deja_una_auditoria_sin_token_ni_codigo(self):
        cupon = self.cupon(valor=5)
        venta = self.pedido_con(cupon)
        self.cancelar_como_dueno(venta)
        registro = RegistroAuditoria.objects.get(accion='cupon_devuelto')
        self.assertEqual((registro.empresa, registro.objeto_id, registro.modelo), (self.empresa, cupon.pk, 'cupon'))
        self.assertEqual(registro.datos['pedido'], venta.numero_factura)
        self.assertEqual(registro.datos['a'], 'disponible')
        texto = f'{registro.descripcion} {registro.datos}'
        self.assertNotIn(cupon.token, texto)
        self.assertNotIn(cupon.codigo_corto, texto)

    def test_la_auditoria_del_vencido_dice_vencido(self):
        cupon = self.cupon(valor=5, dias=2)
        venta = self.pedido_con(cupon)
        with mock.patch('django.utils.timezone.now', return_value=cupon.vence_en + timedelta(hours=1)):
            self.cancelar_como_dueno(venta)
        self.assertEqual(RegistroAuditoria.objects.get(accion='cupon_devuelto').datos['a'], 'vencido')
