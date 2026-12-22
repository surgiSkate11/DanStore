"""Compra robusta T1b (S3): el monto declarado se compara con el total; se avisa, nunca se confirma solo."""
from decimal import Decimal

from django.urls import reverse

from ventas.models import ComprobantePago, Venta
from ventas.tests_comprobante import ComprobanteBase

AVISO_CLIENTE = 'El monto que declaraste no coincide con el total'
AVISO_DUENO = 'no coincide con el total'


class MontoDeclaradoTests(ComprobanteBase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.venta.total, Decimal('5.75'))

    def pagina(self):
        return self.client.get(self.url_pagina())

    def panel(self):
        self.client.force_login(self.dueno)
        return self.client.get(reverse('panel_pedidos'))

    def test_un_monto_distinto_se_acepta_pero_queda_marcado(self):
        respuesta = self.subir(monto='5.00')
        self.assertEqual(respuesta.status_code, 302)
        comprobante = ComprobantePago.objects.get()
        self.assertEqual(comprobante.estado, 'pendiente')
        self.assertTrue(comprobante.monto_no_coincide)
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.estado, 'pendiente_pago')  # nunca se confirma solo

    def test_el_monto_exacto_no_se_marca(self):
        self.subir(monto='5.75')
        self.assertFalse(ComprobantePago.objects.get().monto_no_coincide)

    def test_el_cliente_ve_el_aviso_cuando_no_coincide(self):
        self.subir(monto='5.00')
        self.assertContains(self.pagina(), AVISO_CLIENTE)

    def test_el_cliente_no_ve_el_aviso_cuando_coincide(self):
        self.subir(monto='5.75')
        self.assertNotContains(self.pagina(), AVISO_CLIENTE)

    def test_el_aviso_desaparece_si_sube_otro_comprobante_con_el_monto_correcto(self):
        self.subir(monto='5.00')
        self.subir(monto='5.75')
        self.assertNotContains(self.pagina(), AVISO_CLIENTE)

    def test_el_dueno_ve_el_aviso_con_el_total_en_el_panel(self):
        self.subir(monto='5.00')
        respuesta = self.panel()
        self.assertContains(respuesta, AVISO_DUENO)
        self.assertContains(respuesta, 'Declaró $5.00')
        self.assertContains(respuesta, '$5.75')

    def test_el_dueno_no_ve_el_aviso_si_coincide(self):
        self.subir(monto='5.75')
        self.assertNotContains(self.panel(), AVISO_DUENO)

    def test_confirmar_sigue_siendo_decision_del_dueno(self):
        self.subir(monto='1.00')
        self.client.force_login(self.dueno)
        comprobante = ComprobantePago.objects.get()
        self.client.post(
            reverse('panel_pedido_accion', args=[self.venta.id, 'confirmar_pago']),
            {'estado_actual': 'pendiente_pago', 'comprobante_id': comprobante.pk},
        )
        self.assertEqual(Venta.objects.get(pk=self.venta.pk).estado, 'pagado')
