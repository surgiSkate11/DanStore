"""Diagnóstico 10.5 y 10.6: las llamadas a pasarelas tienen tiempo límite.

Se simula el borde de red (`requests`) y se revisa el `timeout` que recibe.
"""
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from paypalcheckoutsdk.orders import OrdersGetRequest

from empresas import pagos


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
