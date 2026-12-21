"""Compra robusta T1d (S3): el cliente envía un reclamo simple y el dueño lo atiende desde el panel."""
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from empresas.models import AjustesTienda
from empresas.testing import crear_empresa_con_dueno
from ventas.models import RegistroAuditoria, ReclamoPedido, Venta
from ventas.tests_comprobante import ComprobanteBase
from ventas.tests_pedido_publico import IP

RECIBIDO = 'Recibimos tu reclamo. El negocio lo revisará.'
YA_ENVIADO = 'Ya enviaste un reclamo y el negocio lo está revisando.'
AUN_NO = 'Puedes enviar un reclamo cuando tu pedido ya fue entregado o cancelado.'
VACIO = 'Escribe qué pasó con tu pedido.'
LARGO = 'El reclamo es demasiado largo (máximo 1000 caracteres).'


class ReclamoBase(ComprobanteBase):
    def entregar(self, estado='completada', venta=None):
        Venta.objects.filter(pk=(venta or self.venta).pk).update(estado=estado)

    def url_reclamo(self, venta=None, slug=None):
        venta = venta or self.venta
        return reverse('pedido_reclamo_enviar', args=[slug or venta.empresa.slug, venta.token])

    def reclamar(self, texto='Llegó incompleto', venta=None, **extra):
        extra.setdefault('REMOTE_ADDR', IP)
        return self.client.post(self.url_reclamo(venta), {'texto': texto}, **extra)

    def mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)][-1:]


class EnviarReclamoTests(ReclamoBase):
    def test_tras_la_entrega_el_cliente_envia_su_reclamo(self):
        self.entregar()
        respuesta = self.reclamar('Faltó un pan')
        self.assertRedirects(respuesta, self.url_pagina(), fetch_redirect_response=False)
        self.assertEqual(self.mensajes(respuesta), [RECIBIDO])
        reclamo = ReclamoPedido.objects.get()
        self.assertEqual((reclamo.venta, reclamo.texto, reclamo.atendido), (self.venta, 'Faltó un pan', False))

    def test_tras_cancelar_tambien_puede_reclamar(self):
        self.entregar('anulada')
        self.reclamar()
        self.assertEqual(ReclamoPedido.objects.count(), 1)

    def test_queda_auditado_con_el_actor_cliente(self):
        self.entregar()
        self.reclamar()
        registro = RegistroAuditoria.objects.get(accion='pedido_reclamo')
        self.assertIsNone(registro.usuario)
        self.assertEqual(registro.empresa, self.empresa)
        self.assertEqual(registro.objeto_id, self.venta.pk)
        self.assertEqual(registro.datos['actor'], 'cliente')

    def test_antes_de_la_entrega_no_se_reclama(self):
        for estado in ('pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'en_camino'):
            with self.subTest(estado=estado):
                self.entregar(estado)
                self.assertEqual(self.mensajes(self.reclamar()), [AUN_NO])
        self.assertEqual(ReclamoPedido.objects.count(), 0)

    def test_solo_un_reclamo_abierto_por_pedido(self):
        self.entregar()
        self.reclamar('Primero')
        respuesta = self.reclamar('Segundo')
        self.assertEqual(self.mensajes(respuesta), [YA_ENVIADO])
        self.assertEqual(list(ReclamoPedido.objects.values_list('texto', flat=True)), ['Primero'])

    def test_atendido_el_primero_puede_enviar_otro(self):
        self.entregar()
        self.reclamar('Primero')
        ReclamoPedido.objects.update(atendido=True)
        self.reclamar('Segundo')
        self.assertEqual(ReclamoPedido.objects.count(), 2)

    def test_texto_vacio_o_de_mas_de_1000_se_rechaza_y_1000_se_acepta(self):
        self.entregar()
        self.assertEqual(self.mensajes(self.reclamar('   ')), [VACIO])
        self.assertEqual(self.mensajes(self.reclamar('x' * 1001)), [LARGO])
        self.assertEqual(ReclamoPedido.objects.count(), 0)
        self.assertEqual(self.mensajes(self.reclamar('x' * 1000)), [RECIBIDO])
        self.assertEqual(len(ReclamoPedido.objects.get().texto), 1000)

    def test_solo_se_llega_por_el_token_de_la_tienda_correcta(self):
        self.entregar()
        otra, _ = crear_empresa_con_dueno('rival')
        AjustesTienda.objects.create(empresa=otra, exige_cuenta=False)
        respuesta = self.client.post(reverse('pedido_reclamo_enviar', args=[otra.slug, self.venta.token]), {'texto': 'x'})
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(ReclamoPedido.objects.count(), 0)

    def test_solo_acepta_post(self):
        self.entregar()
        self.assertEqual(self.client.get(self.url_reclamo()).status_code, 405)

    def test_tiene_limite_de_intentos_por_ip(self):
        self.entregar()
        codigos = [self.reclamar().status_code for _ in range(11)]
        self.assertEqual(codigos[:10], [302] * 10)
        self.assertEqual(codigos[10], 429)

    def test_la_pagina_ofrece_el_formulario_solo_cuando_corresponde(self):
        self.assertNotContains(self.client.get(self.url_pagina()), self.url_reclamo())
        self.entregar()
        pagina = self.client.get(self.url_pagina())
        self.assertContains(pagina, self.url_reclamo())
        self.assertContains(pagina, 'Tengo un problema con mi pedido')
        self.reclamar()
        pagina = self.client.get(self.url_pagina())
        self.assertNotContains(pagina, self.url_reclamo())
        self.assertContains(pagina, 'Tu reclamo está en revisión')
        ReclamoPedido.objects.update(atendido=True)
        pagina = self.client.get(self.url_pagina())
        self.assertContains(pagina, 'El negocio marcó tu reclamo como atendido')
        self.assertContains(pagina, self.url_reclamo())


class PanelReclamoTests(ReclamoBase):
    def setUp(self):
        super().setUp()
        self.entregar()
        self.reclamar('Faltó un pan <b>fresco</b>')
        self.reclamo = ReclamoPedido.objects.get()
        self.client.force_login(self.dueno)

    def url_alternar(self, reclamo=None):
        return reverse('panel_reclamo_alternar', args=[(reclamo or self.reclamo).pk])

    def test_el_dueno_ve_el_reclamo_en_su_pedido_aunque_el_pedido_ya_no_este_activo(self):
        for filtro in ('completada', 'reclamos'):
            with self.subTest(filtro=filtro):
                respuesta = self.client.get(reverse('panel_pedidos') + f'?estado={filtro}')
                self.assertContains(respuesta, 'Reclamo del cliente')
                self.assertContains(respuesta, 'Faltó un pan &lt;b&gt;fresco&lt;/b&gt;')
                self.assertContains(respuesta, self.url_alternar())

    def test_la_pestana_reclamos_solo_lista_pedidos_con_reclamo_abierto(self):
        otro = self.crear_pedido()
        self.entregar(venta=otro)
        respuesta = self.client.get(reverse('panel_pedidos') + '?estado=reclamos')
        self.assertContains(respuesta, self.venta.numero_factura)
        self.assertNotContains(respuesta, otro.numero_factura)
        ReclamoPedido.objects.update(atendido=True)
        self.assertNotContains(self.client.get(reverse('panel_pedidos') + '?estado=reclamos'), self.venta.numero_factura)

    def test_alternar_marca_atendido_y_reabre_con_auditoria(self):
        respuesta = self.client.post(self.url_alternar(), {'filtro': 'reclamos'})
        self.assertRedirects(respuesta, reverse('panel_pedidos') + '?estado=reclamos', fetch_redirect_response=False)
        self.reclamo.refresh_from_db()
        self.assertTrue(self.reclamo.atendido)
        self.assertEqual(self.reclamo.atendido_por, self.dueno)
        self.assertIsNotNone(self.reclamo.atendido_en)
        registro = RegistroAuditoria.objects.get(accion='reclamo_atendido')
        self.assertEqual((registro.usuario, registro.objeto_id), (self.dueno, self.venta.pk))
        self.client.post(self.url_alternar())
        self.reclamo.refresh_from_db()
        self.assertFalse(self.reclamo.atendido)
        self.assertIsNone(self.reclamo.atendido_por)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='reclamo_reabierto').exists())

    def test_no_reabre_si_ya_hay_otro_reclamo_abierto(self):
        self.client.post(self.url_alternar())  # atendido
        self.reclamar('Otro problema')
        respuesta = self.client.post(self.url_alternar())
        self.assertEqual(ReclamoPedido.objects.filter(atendido=False).count(), 1)
        self.reclamo.refresh_from_db()
        self.assertTrue(self.reclamo.atendido)
        self.assertIn('abierto', ' '.join(self.mensajes(respuesta)))

    def test_otra_empresa_no_puede_alternar_ni_ver_el_reclamo(self):
        otra, dueno_otra = crear_empresa_con_dueno('rival')
        ajeno = Client()
        ajeno.force_login(dueno_otra)
        self.assertEqual(ajeno.post(self.url_alternar()).status_code, 404)
        self.reclamo.refresh_from_db()
        self.assertFalse(self.reclamo.atendido)
        self.assertNotContains(ajeno.get(reverse('panel_pedidos') + '?estado=todos'), 'Faltó un pan')

    def test_alternar_exige_sesion_y_post(self):
        self.assertEqual(self.client.get(self.url_alternar()).status_code, 405)
        anonimo = Client()
        respuesta = anonimo.post(self.url_alternar())
        self.assertEqual(respuesta.status_code, 302)
        self.reclamo.refresh_from_db()
        self.assertFalse(self.reclamo.atendido)
