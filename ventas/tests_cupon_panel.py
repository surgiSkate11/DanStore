"""Referidos R2b: el cupón canjeado en línea se ve como línea propia en el detalle del pedido del dueño.

Decisión del dueño: antes solo aparecía dentro del texto de las notas. Ahora es una línea «Cupón aplicado» con el
descuento (o el premio en productos) y el código corto tapado; el token nunca se muestra.
"""
from django.test import Client
from django.urls import reverse

from clientes.cuentas import crear_cuenta
from cupones import servicio as cupones

from .models import Venta
from .tests_canje_online import CanjeBase
from .tests_checkout_tienda import CLAVE


class CuponEnElPedidoTests(CanjeBase):
    def setUp(self):
        super().setUp()
        self.dueno_client = Client()
        self.dueno_client.force_login(self.dueno)

    def pedido_con(self, cupon):
        self.assertEqual(self.pedir_con(cupon).status_code, 201)
        return Venta.objects.get()

    def panel(self):
        return self.dueno_client.get(reverse('panel_pedidos'))

    def detalle(self, venta):
        return self.dueno_client.get(reverse('detalle_venta', args=[venta.pk]))

    def test_el_panel_muestra_la_linea_con_descripcion_descuento_y_codigo_tapado(self):
        cupon = self.cupon(valor=5, descripcion='Premio Amigo Fiel')
        self.pedido_con(cupon)
        pagina = self.panel()
        self.assertContains(pagina, 'Cupón aplicado')
        self.assertContains(pagina, 'Premio Amigo Fiel')
        self.assertContains(pagina, '−$5.00')
        self.assertContains(pagina, f'código {cupon.codigo_enmascarado}')
        self.assertEqual(len(cupon.codigo_enmascarado), len(cupon.codigo_corto))
        self.assertNotContains(pagina, cupon.codigo_corto)
        self.assertNotContains(pagina, cupon.token)

    def test_el_detalle_de_la_venta_muestra_la_misma_linea_sin_token_ni_codigo_completo(self):
        cupon = self.cupon(tipo='descuento_pct', valor=10, descripcion='Diez por ciento')
        venta = self.pedido_con(cupon)
        pagina = self.detalle(venta)
        self.assertContains(pagina, 'Cupón aplicado')
        self.assertContains(pagina, 'Diez por ciento')
        # El importe sale una sola vez: en la fila «Descuento», no repetido en la línea del cupón.
        self.assertContains(pagina, '−$2.00', count=1)
        self.assertContains(pagina, f'código {cupon.codigo_enmascarado}')
        self.assertNotContains(pagina, cupon.codigo_corto)
        self.assertNotContains(pagina, cupon.token)

    def test_un_cupon_de_productos_muestra_el_premio_y_no_un_descuento(self):
        cupon = self.cupon(tipo='productos', valor=0, productos=[(self.pan, 1)], descripcion='Pan de regalo')
        venta = self.pedido_con(cupon)
        for pagina in (self.panel(), self.detalle(venta)):
            self.assertContains(pagina, 'Pan de regalo')
            self.assertContains(pagina, 'Premio: 1 × Pan')
            self.assertNotContains(pagina, '−$0.00')

    def test_las_notas_de_un_pedido_nuevo_ya_no_repiten_el_cupon(self):
        venta = self.pedido_con(self.cupon(valor=5, descripcion='Premio Amigo Fiel'))
        self.assertEqual(venta.notas, '')
        pagina = self.detalle(venta)
        self.assertNotContains(pagina, 'Notas de la Venta')
        self.assertNotContains(self.panel(), '<dt>Notas</dt>')
        self.assertContains(pagina, 'Premio Amigo Fiel', count=1)

    def test_las_notas_guardadas_de_pedidos_viejos_no_se_tocan(self):
        venta = self.pedido_con(self.cupon(valor=5))
        Venta.objects.filter(pk=venta.pk).update(notas='Cupón aplicado: Premio viejo (descuento $5.00)')
        self.assertContains(self.detalle(venta), 'Cupón aplicado: Premio viejo (descuento $5.00)')

    def test_un_pedido_sin_cupon_no_muestra_la_linea(self):
        self.assertEqual(self.client.post(self.url, self.datos()).status_code, 201)
        venta = Venta.objects.get()
        self.assertNotContains(self.panel(), 'Cupón aplicado')
        self.assertNotContains(self.detalle(venta), 'Cupón aplicado')

    def test_el_cupon_de_otra_empresa_nunca_se_muestra(self):
        venta = self.pedido_con(self.cupon(valor=5, descripcion='Premio propio'))
        cuenta_ajena = crear_cuenta(self.otra, 'Eva Ruiz', '0997654321', 'eva@example.com', CLAVE)
        ajeno = cupones.emitir(self.otra, cuenta_ajena, origen='referido', descripcion='Premio AJENO',
                               tipo='descuento_fijo', valor=9, dias=10)[0]
        type(ajeno).objects.filter(pk=ajeno.pk).update(venta=venta, estado='canjeado', canal_canje='online')
        for pagina in (self.panel(), self.detalle(venta)):
            self.assertContains(pagina, 'Premio propio')
            self.assertNotContains(pagina, 'Premio AJENO')
            self.assertNotContains(pagina, ajeno.codigo_enmascarado)

    def test_la_pagina_del_cliente_sigue_mostrando_el_cupon_una_sola_vez(self):
        cupon = self.cupon(valor=5, descripcion='Premio Amigo Fiel')
        cuerpo = self.pedir_con(cupon).json()
        pagina = self.client.get(cuerpo['url'])
        self.assertContains(pagina, 'Cupón aplicado: Premio Amigo Fiel', count=1)
        self.assertNotContains(pagina, cupon.codigo_corto)
