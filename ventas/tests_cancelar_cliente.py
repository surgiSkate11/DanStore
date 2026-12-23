"""Compra robusta T1c (S3): el cliente cancela su pedido solo mientras el negocio no lo ha confirmado."""
from django.contrib.messages import get_messages
from django.urls import reverse

from ventas.models import ComprobantePago, RegistroAuditoria, Venta
from ventas.tests_comprobante import ComprobanteBase
from ventas.tests_pedido_publico import IP

MENSAJE_CANCELADO = 'Tu pedido fue cancelado.'
MENSAJE_NO_SE_PUEDE = 'Este pedido ya no se puede cancelar desde aquí. Contacta al negocio.'


class CancelarClienteTests(ComprobanteBase):
    def url_cancelar(self, venta=None, slug=None):
        venta = venta or self.venta
        return reverse('pedido_cancelar_cliente', args=[slug or venta.empresa.slug, venta.token])

    def cancelar(self, venta=None, motivo='', **extra):
        extra.setdefault('REMOTE_ADDR', IP)
        return self.client.post(self.url_cancelar(venta), {'motivo': motivo}, **extra)

    def mensajes(self, respuesta):
        """El último aviso de la respuesta (los anteriores siguen en la sesión porque el cliente de prueba no los muestra)."""
        return [str(m) for m in get_messages(respuesta.wsgi_request)][-1:]

    def estado(self, venta=None):
        return Venta.objects.get(pk=(venta or self.venta).pk).estado

    def test_cancela_un_pedido_pendiente_y_no_toca_el_stock(self):
        respuesta = self.cancelar(motivo='Me equivoqué de producto')
        self.assertRedirects(respuesta, self.url_pagina(), fetch_redirect_response=False)
        self.assertEqual(self.estado(), 'anulada')
        self.assertEqual(self.mensajes(respuesta), [MENSAJE_CANCELADO])
        self.pan.refresh_from_db()
        self.assertEqual(self.pan.stock, 10)
        self.assertIn('Me equivoqué de producto', Venta.objects.get(pk=self.venta.pk).notas)

    def test_queda_auditado_con_el_actor_cliente(self):
        self.cancelar(motivo='Ya no lo necesito')
        registro = RegistroAuditoria.objects.get(accion='pedido_cancelar', objeto_id=self.venta.pk)
        self.assertIsNone(registro.usuario)
        self.assertEqual(registro.empresa, self.empresa)
        self.assertEqual(registro.datos['actor'], 'cliente')
        self.assertEqual(registro.datos['de'], 'pendiente_pago')
        self.assertEqual(registro.datos['a'], 'anulada')
        self.assertEqual(registro.datos['stock'], 'sin cambios')
        self.assertEqual(registro.datos['motivo'], 'Ya no lo necesito')

    def test_el_dueno_ve_el_motivo_en_el_panel(self):
        self.cancelar(motivo='Ya no lo necesito')
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('panel_pedidos') + '?estado=anulada')
        self.assertContains(respuesta, 'Cancelado por el cliente. Motivo: Ya no lo necesito')

    def test_el_motivo_es_opcional(self):
        self.assertEqual(self.cancelar().status_code, 302)
        self.assertEqual(self.estado(), 'anulada')
        self.assertEqual(Venta.objects.get(pk=self.venta.pk).notas, '')

    def test_un_motivo_demasiado_largo_no_cancela(self):
        respuesta = self.cancelar(motivo='x' * 301)
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.mensajes(respuesta), ['El motivo es demasiado largo (máximo 300 caracteres).'])
        self.assertFalse(RegistroAuditoria.objects.filter(accion='pedido_cancelar').exists())

    def test_cancela_un_pedido_en_efectivo_que_el_negocio_aun_no_acepta(self):
        venta = self.crear_pedido(metodo_pago='efectivo')
        self.cancelar(venta)
        self.assertEqual(self.estado(venta), 'anulada')

    def test_con_un_comprobante_en_revision_todavia_puede_cancelar(self):
        self.subir(monto='5.75')
        self.cancelar()
        self.assertEqual(self.estado(), 'anulada')
        self.assertEqual(ComprobantePago.objects.get().estado, 'pendiente')

    def test_no_cancela_un_pedido_ya_confirmado(self):
        for estado in ('pagado', 'en_preparacion', 'listo', 'en_camino', 'completada'):
            with self.subTest(estado=estado):
                Venta.objects.filter(pk=self.venta.pk).update(estado=estado)
                respuesta = self.cancelar()
                self.assertEqual(self.estado(), estado)
                self.assertEqual(self.mensajes(respuesta), [MENSAJE_NO_SE_PUEDE])
        self.assertFalse(RegistroAuditoria.objects.filter(accion='pedido_cancelar').exists())

    def test_efectivo_ya_aceptado_no_se_cancela(self):
        venta = self.crear_pedido(metodo_pago='efectivo')
        Venta.objects.filter(pk=venta.pk).update(estado='en_preparacion')
        self.cancelar(venta)
        self.assertEqual(self.estado(venta), 'en_preparacion')

    def test_cancelar_dos_veces_no_vuelve_a_hacer_nada(self):
        self.cancelar()
        respuesta = self.cancelar()
        self.assertEqual(self.mensajes(respuesta), [MENSAJE_NO_SE_PUEDE])
        self.assertEqual(RegistroAuditoria.objects.filter(accion='pedido_cancelar').count(), 1)

    def test_solo_se_llega_por_el_token_de_la_tienda_correcta(self):
        otra = self.pedido_ajeno()
        self.assertEqual(self.cliente_sin_sesion().post(self.url_cancelar(slug='no-existe')).status_code, 404)
        # El pedido de otra empresa con el slug de ésta es 404 y no cambia.
        respuesta = self.client.post(reverse('pedido_cancelar_cliente', args=[self.empresa.slug, otra.token]))
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(self.estado(otra), 'pendiente_pago')

    def test_solo_acepta_post(self):
        self.assertEqual(self.client.get(self.url_cancelar()).status_code, 405)
        self.assertEqual(self.estado(), 'pendiente_pago')

    def test_tiene_limite_de_intentos_por_ip(self):
        codigos = [self.cancelar().status_code for _ in range(11)]
        self.assertEqual(codigos[:10], [302] * 10)
        self.assertEqual(codigos[10], 429)

    def test_la_pagina_ofrece_cancelar_solo_antes_de_la_confirmacion(self):
        pagina = self.client.get(self.url_pagina())
        self.assertContains(pagina, self.url_cancelar())
        self.assertContains(pagina, 'Cancelar mi pedido')
        Venta.objects.filter(pk=self.venta.pk).update(estado='pagado')
        self.assertNotContains(self.client.get(self.url_pagina()), self.url_cancelar())

    def test_la_pagina_muestra_el_aviso_tras_cancelar(self):
        self.cancelar()
        pagina = self.client.get(self.url_pagina())
        self.assertContains(pagina, MENSAJE_CANCELADO)
        self.assertNotContains(pagina, self.url_cancelar())

    # ── ayudas ──
    def cliente_sin_sesion(self):
        from django.test import Client
        return Client()

    def pedido_ajeno(self):
        from empresas.models import AjustesTienda
        from empresas.testing import crear_empresa_con_dueno
        otra, _ = crear_empresa_con_dueno('rival')
        AjustesTienda.objects.create(empresa=otra, exige_cuenta=False)
        producto = self.crear_producto(otra, 'Torta rival', '7.00', stock=4)
        respuesta = self.enviar(self.datos(producto=producto, zona=''), url=reverse('pedido_crear', args=[otra.slug]))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        return Venta.objects.get(empresa=otra)
