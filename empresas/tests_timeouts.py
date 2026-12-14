"""Diagnóstico 10.5 y 10.6: las llamadas a pasarelas tienen tiempo límite.

Se simula el borde de red (`requests`) y se revisa el `timeout` que recibe.
"""
from types import SimpleNamespace
from unittest import mock

import requests
from django.contrib.messages import get_messages
from django.test import SimpleTestCase
from django.urls import reverse
from paypalcheckoutsdk.orders import OrdersGetRequest

from empresas import pagos
from empresas.models import ConfiguracionSaaS, PagoSuscripcion
from empresas.tests_pagos import BasePagos


def respuesta_json(texto):
    return mock.Mock(
        status_code=200, content=texto.encode(), text=texto,
        headers={'content-type': 'application/json'},
    )


class TimeoutStripeTests(SimpleTestCase):
    def test_stripe_usa_el_timeout_de_las_pasarelas(self):
        import stripe
        with mock.patch('requests.Session.request') as request:
            request.return_value = respuesta_json('{"id": "cs_1", "object": "checkout.session"}')
            stripe.checkout.Session.retrieve('cs_1', api_key='sk_test_x')
        self.assertEqual(request.call_args.kwargs['timeout'], pagos.TIMEOUT_SEGUNDOS)


class TimeoutPayPalTests(SimpleTestCase):
    def test_paypal_usa_el_timeout_de_las_pasarelas(self):
        config = SimpleNamespace(paypal_client_id='pp_id', paypal_secret_key='pp_secret')
        cliente = pagos.cliente_paypal(config)
        with mock.patch('requests.request') as request:
            request.return_value = respuesta_json(
                '{"access_token": "t", "expires_in": 3600, "token_type": "Bearer", "status": "COMPLETED"}'
            )
            cliente.execute(OrdersGetRequest('ORDEN-1'))
        # Una llamada pide el token y otra consulta la orden: ambas con tiempo límite.
        self.assertEqual(request.call_count, 2)
        for llamada in request.call_args_list:
            self.assertEqual(llamada.kwargs.get('timeout'), pagos.TIMEOUT_SEGUNDOS)


class TimeoutCheckoutTests(BasePagos):
    """El checkout (vista pública) llama a cada pasarela con tiempo límite."""

    def setUp(self):
        super().setUp()
        ConfiguracionSaaS.objects.filter(pk=1).update(
            payphone_token='pp-token', payphone_active=True,
            coinbase_api_key='cb-key', coinbase_active=True,
        )

    def _pagar(self, pasarela):
        return self.client.get(reverse('procesar_pago_saas', args=[pasarela, self.plan.id, 'mensual']))

    def _respuesta(self, datos, status=200):
        respuesta = mock.Mock(status_code=status)
        respuesta.json.return_value = datos
        return respuesta

    def _assert_timeout(self, post):
        self.assertTrue(post.called)
        self.assertEqual(post.call_args.kwargs.get('timeout'), pagos.TIMEOUT_SEGUNDOS)

    @mock.patch('requests.post')
    def test_payphone_usa_timeout(self, post):
        post.return_value = self._respuesta({'paymentUrl': 'https://pay.test/x'})
        self._pagar('payphone')
        self._assert_timeout(post)

    @mock.patch('requests.post')
    def test_mercadopago_usa_timeout(self, post):
        post.return_value = self._respuesta({'id': 'MP1', 'init_point': 'https://mp.test/x'}, 201)
        self._pagar('mercadopago')
        self._assert_timeout(post)

    @mock.patch('requests.post')
    def test_coinbase_usa_timeout(self, post):
        post.return_value = self._respuesta({'data': {'hosted_url': 'https://cb.test/x'}}, 201)
        self._pagar('coinbase')
        self._assert_timeout(post)

    @mock.patch('requests.post')
    def test_razorpay_usa_timeout(self, post):
        post.return_value = self._respuesta({'id': 'plink_1', 'short_url': 'https://rzp.test/x'})
        self._pagar('razorpay')
        self._assert_timeout(post)

    def test_paypal_checkout_usa_el_timeout_de_las_pasarelas(self):
        with mock.patch('requests.request') as request:
            request.return_value = respuesta_json(
                '{"access_token": "t", "expires_in": 3600, "token_type": "Bearer", "id": "ORDEN1",'
                ' "links": [{"rel": "approve", "href": "https://paypal.test/aprobar", "method": "GET"}]}'
            )
            respuesta = self._pagar('paypal')
        self.assertRedirects(respuesta, 'https://paypal.test/aprobar', fetch_redirect_response=False)
        self.assertEqual(request.call_count, 2)  # token + crear orden
        for llamada in request.call_args_list:
            self.assertEqual(llamada.kwargs.get('timeout'), pagos.TIMEOUT_SEGUNDOS)

    def test_si_la_pasarela_no_responde_el_usuario_ve_un_aviso_en_espanol(self):
        for pasarela in ('payphone', 'mercadopago', 'coinbase', 'razorpay'):
            with self.subTest(pasarela=pasarela), mock.patch('requests.post', side_effect=requests.Timeout):
                respuesta = self._pagar(pasarela)
                self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
                mensajes = [str(m) for m in get_messages(respuesta.wsgi_request)]
                self.assertTrue(any('No pudimos conectar con' in m for m in mensajes), mensajes)
                self.assertFalse(PagoSuscripcion.objects.filter(pasarela=pasarela).exists())
