"""Pulido P1 / T2 (S3): el pedido se hace SOLO desde la página; ya no se ofrece WhatsApp para pedir ni para avisar.

Antes (Sprint 1 / T7) este archivo probaba el aviso opcional por WhatsApp después del pedido; esas pruebas se
reemplazaron por las de la decisión del dueño (L3 de odd/tasks/pulido-fase.md).
"""
from urllib.parse import parse_qs, urlsplit

from django.urls import reverse

from ventas.models import Venta
from ventas.pedidos import enlace_whatsapp_pedido
from ventas.tests_pedido_publico import PedidoBase

NUMERO = '593991234567'


class SinWhatsappParaPedirTests(PedidoBase):
    def configurar_numero(self, numero=NUMERO):
        self.empresa.telefono_whatsapp = numero
        self.empresa.save(update_fields=['telefono_whatsapp'])

    def test_la_respuesta_del_pedido_no_trae_whatsapp_url_y_si_numero_estado_y_enlace(self):
        for numero in (NUMERO, ''):
            self.configurar_numero(numero)
            respuesta = self.enviar()
            self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
            cuerpo = respuesta.json()
            venta = Venta.objects.latest('pk')
            self.assertNotIn('whatsapp_url', cuerpo)
            self.assertNotIn('wa.me', respuesta.content.decode())
            self.assertEqual(cuerpo['numero'], venta.numero_factura)
            self.assertEqual(cuerpo['url'], reverse('pedido_publico', args=[self.empresa.slug, venta.token]))
            self.assertTrue(cuerpo['estado'])

    def test_el_carrito_y_la_pantalla_de_pedido_recibido_no_ofrecen_whatsapp(self):
        self.configurar_numero()
        html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        for ausente in ('id="btnCheckout"', 'Pedir por WhatsApp', 'Avisar por WhatsApp', 'doneWhatsapp',
                        'whatsapp_url', 'escríbenos por WhatsApp'):
            self.assertNotIn(ausente, html)
        # Lo que sí hay: pedir desde la página y la confirmación con número, estado y enlace al pedido.
        for presente in ('id="btnPedido"', 'Hacer pedido', 'id="doneNumero"', 'id="doneEstado"', 'id="doneLink"'):
            self.assertIn(presente, html)
        # El único wa.me de la tienda es el contacto general (hero/footer), nunca uno armado por el JS.
        self.assertNotIn('wa.me/${', html)

    def test_la_pagina_del_pedido_ya_no_ofrece_avisar_por_whatsapp(self):
        self.configurar_numero()
        self.enviar()
        venta = Venta.objects.get()
        respuesta = self.client.get(reverse('pedido_publico', args=[self.empresa.slug, venta.token]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Avisar por WhatsApp')
        self.assertNotContains(respuesta, 'wa.me')
        self.assertContains(respuesta, venta.numero_factura)

    def test_el_contacto_general_de_la_tienda_sigue_como_soporte(self):
        self.configurar_numero()
        respuesta = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertContains(respuesta, f'https://wa.me/{NUMERO}')
        self.assertContains(respuesta, 'id="socialWhatsappFooter"')

    def test_la_funcion_enlace_whatsapp_pedido_se_conserva_y_sigue_funcionando(self):
        self.configurar_numero('+593 99-123 4567')
        self.enviar()
        venta = Venta.objects.get()
        enlace = enlace_whatsapp_pedido(venta, 'http://testserver/pedido/')
        partes = urlsplit(enlace)
        self.assertEqual((partes.scheme, partes.netloc, partes.path), ('https', 'wa.me', '/' + NUMERO))
        texto = parse_qs(partes.query)['text'][0]
        self.assertIn(venta.numero_factura, texto)
        self.assertIn(f'Total: ${venta.total}', texto)
        self.configurar_numero('')
        venta.empresa.refresh_from_db()
        self.assertEqual(enlace_whatsapp_pedido(venta, 'http://testserver/pedido/'), '')
