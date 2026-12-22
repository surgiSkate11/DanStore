"""Compra robusta T1e (S1): la página del pedido muestra el QR de pago junto a las cuentas (solo transferencia)."""
from django.core.files.base import ContentFile
from django.test import override_settings

from empresas.models import AjustesTienda
from empresas.testing import crear_empresa_con_dueno
from ventas.tests_comprobante import ComprobanteBase


class QrEnElPedidoTests(ComprobanteBase):
    def poner_qr(self, empresa, nombre='qr.png'):
        ajustes = AjustesTienda.de(empresa)
        ajustes.qr_pago.save(nombre, ContentFile(b'x'), save=True)
        return ajustes.qr_pago.url

    def test_el_pedido_por_transferencia_muestra_el_qr_del_negocio(self):
        url = self.poner_qr(self.empresa)
        pagina = self.client.get(self.url_pagina())
        self.assertContains(pagina, url)
        self.assertContains(pagina, 'Paga con el QR')

    def test_sin_qr_la_pagina_no_lo_menciona(self):
        self.assertNotContains(self.client.get(self.url_pagina()), 'Paga con el QR')

    def test_el_pedido_en_efectivo_no_muestra_el_qr(self):
        self.poner_qr(self.empresa)
        efectivo = self.crear_pedido(metodo_pago='efectivo')
        self.assertNotContains(self.client.get(self.url_pagina(efectivo)), 'Paga con el QR')

    def test_nunca_se_muestra_el_qr_de_otra_empresa(self):
        otra, _ = crear_empresa_con_dueno('rival')
        url_ajeno = self.poner_qr(otra, 'ajeno.png')
        self.assertNotContains(self.client.get(self.url_pagina()), url_ajeno)

    def test_con_la_tienda_suspendida_no_se_muestra_el_qr(self):
        self.poner_qr(self.empresa)
        self.empresa.suscripcion.delete()
        self.assertNotContains(self.client.get(self.url_pagina()), 'Paga con el QR')
