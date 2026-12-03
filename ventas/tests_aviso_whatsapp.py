"""Sprint 1 / T7 (3.16.0): aviso opcional por WhatsApp después del pedido (S12)."""
from urllib.parse import parse_qs, quote, urlsplit

from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno
from ventas.models import Venta
from ventas.tests_pedido_publico import PedidoBase

NUMERO = '593991234567'


def mensaje_de(enlace):
    """Texto ya decodificado del parámetro `text` de un enlace wa.me."""
    return parse_qs(urlsplit(enlace).query)['text'][0]


class AvisoWhatsappPedidoTests(PedidoBase):
    def configurar_numero(self, numero=NUMERO, empresa=None):
        empresa = empresa or self.empresa
        empresa.telefono_whatsapp = numero
        empresa.save(update_fields=['telefono_whatsapp'])

    def test_json_trae_enlace_wa_me_con_numero_pedido_y_url_absoluta(self):
        self.configurar_numero()
        respuesta = self.enviar()
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        cuerpo = respuesta.json()
        venta = Venta.objects.get()
        url_pagina = 'http://testserver' + reverse('pedido_publico', args=[self.empresa.slug, venta.token])
        partes = urlsplit(cuerpo['whatsapp_url'])
        self.assertEqual((partes.scheme, partes.netloc, partes.path), ('https', 'wa.me', '/' + NUMERO))
        texto = mensaje_de(cuerpo['whatsapp_url'])
        self.assertIn(venta.numero_factura, texto)
        self.assertIn(url_pagina, texto)
        # Codificado: sin espacios, saltos ni tildes sin escapar; el texto se recupera exacto.
        self.assertNotIn(' ', cuerpo['whatsapp_url'])
        self.assertIn(quote(url_pagina, safe=''), cuerpo['whatsapp_url'])
        # Lo que ya devolvía no cambia.
        self.assertEqual(cuerpo['numero'], venta.numero_factura)
        self.assertEqual(cuerpo['url'], reverse('pedido_publico', args=[self.empresa.slug, venta.token]))

    def test_numero_con_simbolos_se_limpia_a_digitos(self):
        self.configurar_numero('+593 99-123 4567')
        enlace = self.enviar().json()['whatsapp_url']
        self.assertEqual(urlsplit(enlace).path, '/' + NUMERO)

    def test_empresa_sin_numero_no_trae_enlace_y_el_pedido_se_crea(self):
        self.configurar_numero('')
        respuesta = self.enviar()
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        cuerpo = respuesta.json()
        self.assertTrue(cuerpo['ok'])
        self.assertEqual(cuerpo['whatsapp_url'], '')
        self.assertEqual(Venta.objects.count(), 1)

    def test_nunca_usa_el_numero_de_otra_empresa(self):
        otra, _ = crear_empresa_con_dueno('otra-tienda')
        self.configurar_numero('593988888888', empresa=otra)
        self.configurar_numero('')
        cuerpo = self.enviar().json()
        self.assertEqual(cuerpo['whatsapp_url'], '')
        self.configurar_numero()
        enlace = self.enviar().json()['whatsapp_url']
        self.assertEqual(urlsplit(enlace).path, '/' + NUMERO)
        self.assertNotIn('593988888888', enlace)

    def test_pagina_del_pedido_ofrece_el_mismo_aviso(self):
        self.configurar_numero()
        self.enviar()
        venta = Venta.objects.get()
        pagina = reverse('pedido_publico', args=[self.empresa.slug, venta.token])
        respuesta = self.client.get(pagina)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Avisar por WhatsApp')
        enlace = respuesta.context['whatsapp_url']
        self.assertEqual(urlsplit(enlace).path, '/' + NUMERO)
        texto = mensaje_de(enlace)
        self.assertIn(venta.numero_factura, texto)
        self.assertIn('http://testserver' + pagina, texto)
        self.assertContains(respuesta, 'href="' + enlace.replace('&', '&amp;') + '"')

    def test_pagina_del_pedido_sin_numero_no_muestra_el_aviso(self):
        self.configurar_numero('')
        self.enviar()
        venta = Venta.objects.get()
        respuesta = self.client.get(reverse('pedido_publico', args=[self.empresa.slug, venta.token]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Avisar por WhatsApp')
        self.assertNotContains(respuesta, 'wa.me')

    def test_pagina_del_pedido_no_usa_el_numero_de_otra_empresa(self):
        otra, _ = crear_empresa_con_dueno('otra-tienda')
        self.configurar_numero('593988888888', empresa=otra)
        self.configurar_numero('')
        self.enviar()
        venta = Venta.objects.get()
        respuesta = self.client.get(reverse('pedido_publico', args=[self.empresa.slug, venta.token]))
        self.assertNotContains(respuesta, '593988888888')

    def test_tienda_publica_sigue_con_el_boton_wa_me_del_carrito_y_la_ruta_del_pedido(self):
        self.configurar_numero()
        respuesta = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'id="btnCheckout"')
        self.assertContains(respuesta, 'Pedir por WhatsApp')
        self.assertContains(respuesta, f"whatsapp: '{NUMERO}'")
        self.assertContains(respuesta, 'https://wa.me/${wa}?text=')
        self.assertContains(respuesta, 'whatsapp_url')  # el JS usa el enlace que arma el servidor
