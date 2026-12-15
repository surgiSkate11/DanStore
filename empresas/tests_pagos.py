"""T8 (3.9.8, S9): el pago de la suscripción se verifica con la pasarela antes de renovar.

Las pasarelas se simulan en el borde de red (SDK de Stripe y PayPal, `requests`), así que
estas pruebas no necesitan llaves ni internet. La prueba real en sandbox es manual.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

import requests
from django.contrib.messages import get_messages
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import ConfiguracionSaaS, PagoSuscripcion, Plan, SuscripcionEmpresa
from .testing import crear_empresa_con_dueno

MENSAJE_PENDIENTE = "Recibimos tu pago. Lo confirmaremos en breve y tu plan se renovará"
MENSAJE_CONFIRMADO = "¡Pago confirmado!"
MENSAJE_YA_APLICADO = "Este pago ya se aplicó a tu suscripción."


def _respuesta_json(datos, status=200):
    respuesta = mock.Mock(status_code=status)
    respuesta.json.return_value = datos
    return respuesta


class BasePagos(TestCase):
    def setUp(self):
        ConfiguracionSaaS.objects.create(
            id=1, stripe_secret_key='sk_test_x', paypal_client_id='pp_id',
            paypal_secret_key='pp_secret', mercadopago_token='TEST-mp',
            razorpay_key_id='rzp_test_id', razorpay_key_secret='rzp_secret',
            # Estas pruebas usan estas pasarelas: tienen que estar activadas (3.9.15).
            stripe_active=True, paypal_active=True, mercadopago_active=True, razorpay_active=True,
        )
        self.empresa, self.dueno = crear_empresa_con_dueno('pagos', suscripcion=False)
        self.plan = Plan.objects.create(nombre='Pro', precio_mensual=Decimal('10.00'),
                                        precio_anual=Decimal('100.00'))
        self.ahora = timezone.now().replace(microsecond=0)
        self.suscripcion = SuscripcionEmpresa.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
            fecha_inicio=self.ahora - timedelta(days=27),
            fecha_vencimiento=self.ahora + timedelta(days=3),
        )
        self.client.force_login(self.dueno)

    def _pago(self, pasarela='stripe', referencia='cs_test_1', tipo_plan='mensual',
              monto=Decimal('10.00'), empresa=None):
        return PagoSuscripcion.objects.create(
            empresa=empresa or self.empresa, plan=self.plan, tipo_plan=tipo_plan,
            pasarela=pasarela, referencia=referencia, monto=monto,
        )

    def _vencimiento(self):
        return SuscripcionEmpresa.objects.get(empresa=self.empresa).fecha_vencimiento

    def _mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def _retorno(self, params, tipo_plan='mensual'):
        url = reverse('pago_exitoso', args=[self.plan.id, tipo_plan])
        return self.client.get(url, params)


class CrearCheckoutRegistraPagoPendienteTests(BasePagos):
    """Al crear el checkout se guarda un pago pendiente con la referencia de la pasarela."""

    def _pagar(self, metodo, tipo_plan='mensual'):
        return self.client.get(reverse('procesar_pago_saas', args=[metodo, self.plan.id, tipo_plan]))

    @mock.patch('stripe.checkout.Session.create')
    def test_stripe_guarda_pago_pendiente_y_pide_el_id_de_sesion_al_volver(self, crear):
        crear.return_value = SimpleNamespace(id='cs_test_1', url='https://checkout.stripe.com/x')
        respuesta = self._pagar('stripe', 'anual')
        self.assertRedirects(respuesta, 'https://checkout.stripe.com/x', fetch_redirect_response=False)
        pago = PagoSuscripcion.objects.get()
        self.assertEqual((pago.pasarela, pago.referencia, pago.estado, pago.monto, pago.tipo_plan,
                          pago.empresa, pago.plan, pago.id_pago),
                         ('stripe', 'cs_test_1', 'pendiente', Decimal('100.00'), 'anual',
                          self.empresa, self.plan, None))
        kwargs = crear.call_args.kwargs
        self.assertTrue(kwargs['success_url'].endswith(
            '?pasarela=stripe&session_id={CHECKOUT_SESSION_ID}'))
        self.assertEqual(kwargs['client_reference_id'], str(pago.codigo))

    @mock.patch('empresas.views.PayPalHttpClient')
    def test_paypal_guarda_el_id_de_la_orden(self, cliente):
        cliente.return_value.execute.return_value = SimpleNamespace(result=SimpleNamespace(
            id='ORDEN1', links=[SimpleNamespace(rel='approve', href='https://paypal.test/aprobar')]))
        respuesta = self._pagar('paypal')
        self.assertRedirects(respuesta, 'https://paypal.test/aprobar', fetch_redirect_response=False)
        pago = PagoSuscripcion.objects.get()
        self.assertEqual((pago.pasarela, pago.referencia, pago.monto), ('paypal', 'ORDEN1', Decimal('10.00')))
        cuerpo = cliente.return_value.execute.call_args.args[0].body
        self.assertTrue(cuerpo['application_context']['return_url'].endswith('?pasarela=paypal'))
        self.assertEqual(cuerpo['purchase_units'][0]['custom_id'], str(pago.codigo))

    @mock.patch('requests.post')
    def test_mercadopago_guarda_la_preferencia_y_manda_nuestra_referencia(self, post):
        post.return_value = _respuesta_json({'id': 'PREF1', 'init_point': 'https://mp.test/pagar'}, 201)
        respuesta = self._pagar('mercadopago')
        self.assertRedirects(respuesta, 'https://mp.test/pagar', fetch_redirect_response=False)
        pago = PagoSuscripcion.objects.get()
        self.assertEqual((pago.pasarela, pago.referencia), ('mercadopago', 'PREF1'))
        datos = post.call_args.kwargs['json']
        self.assertEqual(datos['external_reference'], str(pago.codigo))
        self.assertEqual(datos['items'][0]['currency_id'], 'USD')
        self.assertTrue(datos['back_urls']['success'].endswith('?pasarela=mercadopago'))

    @mock.patch('requests.post')
    def test_razorpay_guarda_el_link_y_usa_una_referencia_unica(self, post):
        post.return_value = _respuesta_json({'id': 'plink_1', 'short_url': 'https://rzp.test/x'})
        respuesta = self._pagar('razorpay')
        self.assertRedirects(respuesta, 'https://rzp.test/x', fetch_redirect_response=False)
        pago = PagoSuscripcion.objects.get()
        self.assertEqual((pago.pasarela, pago.referencia), ('razorpay', 'plink_1'))
        datos = post.call_args.kwargs['json']
        self.assertEqual(datos['reference_id'], str(pago.codigo))
        self.assertTrue(datos['callback_url'].endswith('?pasarela=razorpay'))

    def _activar(self, **campos):
        ConfiguracionSaaS.objects.filter(id=1).update(**campos)

    @mock.patch('requests.post')
    def test_payphone_guarda_el_pago_pendiente_con_una_referencia_unica(self, post):
        self._activar(payphone_token='pp_token', payphone_active=True)
        post.return_value = _respuesta_json({'paymentId': 12345, 'paymentUrl': 'https://payphone.test/pagar'})
        respuesta = self._pagar('payphone')
        self.assertRedirects(respuesta, 'https://payphone.test/pagar', fetch_redirect_response=False)
        pago = PagoSuscripcion.objects.get()
        self.assertEqual((pago.pasarela, pago.referencia, pago.estado), ('payphone', '12345', 'pendiente'))
        self.assertEqual(post.call_args.kwargs['json']['clientTransactionId'], str(pago.codigo))

    @mock.patch('requests.post')
    def test_coinbase_guarda_el_pago_pendiente_y_manda_nuestra_referencia(self, post):
        self._activar(coinbase_api_key='cb_key', coinbase_active=True)
        post.return_value = _respuesta_json(
            {'data': {'id': 'charge-1', 'hosted_url': 'https://commerce.test/pagar'}}, 201)
        respuesta = self._pagar('coinbase')
        self.assertRedirects(respuesta, 'https://commerce.test/pagar', fetch_redirect_response=False)
        pago = PagoSuscripcion.objects.get()
        self.assertEqual((pago.pasarela, pago.referencia, pago.estado), ('coinbase', 'charge-1', 'pendiente'))
        self.assertEqual(post.call_args.kwargs['json']['metadata'], {'codigo': str(pago.codigo)})

    @mock.patch('requests.post')
    def test_si_la_pasarela_falla_no_queda_ningun_pago(self, post):
        post.return_value = _respuesta_json({}, 500)
        respuesta = self._pagar('mercadopago')
        self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
        self.assertFalse(PagoSuscripcion.objects.exists())
        self.assertEqual(self._mensajes(respuesta), [
            "No pudimos conectar con Mercadopago. Intenta de nuevo o elige otro método de pago."])


def _sesion_stripe(**cambios):
    datos = dict(id='cs_test_1', payment_status='paid', amount_total=1000, currency='usd',
                 payment_intent='pi_1', client_reference_id=None)
    datos.update(cambios)
    return SimpleNamespace(**datos)


class VerificarStripeTests(BasePagos):
    def setUp(self):
        super().setUp()
        self.pago = self._pago()
        self.retrieve = mock.patch('stripe.checkout.Session.retrieve').start()
        self.addCleanup(mock.patch.stopall)
        self.retrieve.return_value = _sesion_stripe(client_reference_id=str(self.pago.codigo))
        self.params = {'pasarela': 'stripe', 'session_id': 'cs_test_1'}

    def test_pago_aprobado_renueva_desde_el_vencimiento_y_guarda_el_id(self):
        vencimiento = self._vencimiento()
        respuesta = self._retorno(self.params)
        self.assertRedirects(respuesta, reverse('dashboard_router'), fetch_redirect_response=False)
        self.assertEqual(self._vencimiento(), SuscripcionEmpresa.sumar_periodo(vencimiento, 'mensual'))
        self.pago.refresh_from_db()
        self.assertEqual((self.pago.estado, self.pago.id_pago), ('confirmado', 'pi_1'))
        self.assertIsNotNone(self.pago.confirmado_en)
        self.assertTrue(any(MENSAJE_CONFIRMADO in m for m in self._mensajes(respuesta)))
        self.retrieve.assert_called_once_with('cs_test_1', api_key='sk_test_x')

    def test_volver_a_abrir_la_url_no_renueva_dos_veces(self):
        self._retorno(self.params)
        vencimiento = self._vencimiento()
        respuesta = self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)
        self.assertIn(MENSAJE_YA_APLICADO, self._mensajes(respuesta))

    def _sin_renovar(self, **sesion):
        self.retrieve.return_value = _sesion_stripe(**{'client_reference_id': str(self.pago.codigo), **sesion})
        vencimiento = self._vencimiento()
        respuesta = self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)
        self.pago.refresh_from_db()
        self.assertEqual((self.pago.estado, self.pago.id_pago), ('pendiente', None))
        self.assertTrue(any(MENSAJE_PENDIENTE in m for m in self._mensajes(respuesta)))

    def test_pago_sin_cobrar_no_renueva(self):
        self._sin_renovar(payment_status='unpaid')

    def test_monto_menor_no_renueva(self):
        self._sin_renovar(amount_total=999)

    def test_otra_moneda_no_renueva(self):
        self._sin_renovar(currency='eur')

    def test_sesion_de_otro_pago_no_renueva(self):
        self._sin_renovar(client_reference_id='otro-codigo')

    def test_error_de_la_pasarela_no_da_500_ni_renueva(self):
        import stripe
        self.retrieve.side_effect = stripe.error.APIConnectionError('sin red')
        vencimiento = self._vencimiento()
        respuesta = self._retorno(self.params)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self._vencimiento(), vencimiento)
        self.assertTrue(any(MENSAJE_PENDIENTE in m for m in self._mensajes(respuesta)))

    def test_el_pago_de_otra_empresa_no_renueva_a_nadie(self):
        otra, otro_dueno = crear_empresa_con_dueno('pagos-otra')
        vencimiento_otra = otra.suscripcion.fecha_vencimiento
        vencimiento = self._vencimiento()
        self.client.force_login(otro_dueno)
        self._retorno(self.params)
        otra.suscripcion.refresh_from_db()
        self.assertEqual(otra.suscripcion.fecha_vencimiento, vencimiento_otra)
        self.assertEqual(self._vencimiento(), vencimiento)
        self.retrieve.assert_not_called()
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, 'pendiente')

    def test_url_con_otro_tipo_de_plan_no_renueva(self):
        vencimiento = self._vencimiento()
        self._retorno(self.params, tipo_plan='anual')
        self.assertEqual(self._vencimiento(), vencimiento)
        self.retrieve.assert_not_called()

    def test_sin_suscripcion_un_pago_verificado_la_crea(self):
        self.suscripcion.delete()
        self._retorno(self.params)
        suscripcion = SuscripcionEmpresa.objects.get(empresa=self.empresa)
        self.assertEqual((suscripcion.plan, suscripcion.tipo_plan), (self.plan, 'mensual'))
        self.assertGreater(suscripcion.fecha_vencimiento, timezone.now() + timedelta(days=27))

    def test_pago_verificado_no_reactiva_una_empresa_dada_de_baja(self):
        self.empresa.activa = False
        self.empresa.save(update_fields=['activa'])
        respuesta = self._retorno(self.params)
        self.empresa.refresh_from_db()
        self.assertFalse(self.empresa.activa)
        self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
        self.assertTrue(any('tu empresa está desactivada' in m for m in self._mensajes(respuesta)))

    def test_error_inesperado_de_la_pasarela_no_da_500(self):
        self.retrieve.side_effect = ValueError('respuesta rara')
        vencimiento = self._vencimiento()
        respuesta = self._retorno(self.params)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self._vencimiento(), vencimiento)
        self.assertTrue(any(MENSAJE_PENDIENTE in m for m in self._mensajes(respuesta)))

    def test_el_mismo_id_de_pago_no_se_guarda_dos_veces(self):
        self._retorno(self.params)
        otro = self._pago(referencia='cs_test_2')
        otro.estado, otro.id_pago = 'confirmado', 'pi_1'
        with self.assertRaises(IntegrityError), transaction.atomic():
            otro.save()


class VerificarPayPalTests(BasePagos):
    def setUp(self):
        super().setUp()
        self.pago = self._pago('paypal', 'ORDEN1')
        self.cliente = mock.patch('empresas.pagos.PayPalHttpClient').start()
        self.addCleanup(mock.patch.stopall)
        self.params = {'pasarela': 'paypal', 'token': 'ORDEN1', 'PayerID': 'X'}

    def _orden(self, status, valor='10.00', moneda='USD', estado_captura='COMPLETED',
               custom_id_en_captura=False):
        captura = SimpleNamespace(id='CAP1', status=estado_captura,
                                  amount=SimpleNamespace(value=valor, currency_code=moneda))
        unidad = SimpleNamespace(payments=SimpleNamespace(captures=[captura]))
        # La respuesta de la captura trae custom_id dentro de la captura; la de GET, en la unidad.
        setattr(captura if custom_id_en_captura else unidad, 'custom_id', str(self.pago.codigo))
        return SimpleNamespace(result=SimpleNamespace(id='ORDEN1', status=status, purchase_units=[unidad]))

    def test_orden_aprobada_se_captura_y_renueva(self):
        aprobada = SimpleNamespace(result=SimpleNamespace(id='ORDEN1', status='APPROVED', purchase_units=[]))
        self.cliente.return_value.execute.side_effect = [aprobada, self._orden('COMPLETED')]
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), SuscripcionEmpresa.sumar_periodo(vencimiento, 'mensual'))
        self.pago.refresh_from_db()
        self.assertEqual((self.pago.estado, self.pago.id_pago), ('confirmado', 'CAP1'))
        tipos = [type(c.args[0]).__name__ for c in self.cliente.return_value.execute.call_args_list]
        self.assertEqual(tipos, ['OrdersGetRequest', 'OrdersCaptureRequest'])

    def test_custom_id_dentro_de_la_captura_tambien_renueva(self):
        aprobada = SimpleNamespace(result=SimpleNamespace(id='ORDEN1', status='APPROVED', purchase_units=[]))
        self.cliente.return_value.execute.side_effect = [
            aprobada, self._orden('COMPLETED', custom_id_en_captura=True)]
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), SuscripcionEmpresa.sumar_periodo(vencimiento, 'mensual'))

    def test_si_la_captura_falla_porque_ya_estaba_capturada_se_consulta_de_nuevo(self):
        aprobada = SimpleNamespace(result=SimpleNamespace(id='ORDEN1', status='APPROVED', purchase_units=[]))
        self.cliente.return_value.execute.side_effect = [
            aprobada, IOError('ORDER_ALREADY_CAPTURED'), self._orden('COMPLETED')]
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), SuscripcionEmpresa.sumar_periodo(vencimiento, 'mensual'))
        tipos = [type(c.args[0]).__name__ for c in self.cliente.return_value.execute.call_args_list]
        self.assertEqual(tipos, ['OrdersGetRequest', 'OrdersCaptureRequest', 'OrdersGetRequest'])

    def test_captura_por_otro_monto_no_renueva(self):
        aprobada = SimpleNamespace(result=SimpleNamespace(id='ORDEN1', status='APPROVED', purchase_units=[]))
        self.cliente.return_value.execute.side_effect = [aprobada, self._orden('COMPLETED', valor='1.00')]
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)

    def test_orden_sin_aprobar_no_se_captura_ni_renueva(self):
        self.cliente.return_value.execute.return_value = SimpleNamespace(
            result=SimpleNamespace(id='ORDEN1', status='CREATED', purchase_units=[]))
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)
        self.assertEqual(self.cliente.return_value.execute.call_count, 1)


class VerificarMercadoPagoTests(BasePagos):
    def setUp(self):
        super().setUp()
        self.pago = self._pago('mercadopago', 'PREF1')
        self.get = mock.patch('empresas.pagos.requests.get').start()
        self.addCleanup(mock.patch.stopall)
        self.params = {'pasarela': 'mercadopago', 'payment_id': '123', 'status': 'approved',
                       'preference_id': 'PREF1', 'external_reference': str(self.pago.codigo)}

    def _pago_mp(self, **cambios):
        datos = dict(id=123, status='approved', transaction_amount=10.0, currency_id='USD',
                     external_reference=str(self.pago.codigo))
        datos.update(cambios)
        return _respuesta_json(datos)

    def test_pago_aprobado_renueva(self):
        self.get.return_value = self._pago_mp()
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), SuscripcionEmpresa.sumar_periodo(vencimiento, 'mensual'))
        self.pago.refresh_from_db()
        self.assertEqual((self.pago.estado, self.pago.id_pago), ('confirmado', '123'))
        self.assertEqual(self.get.call_args.args[0], 'https://api.mercadopago.com/v1/payments/123')

    def test_la_url_dice_approved_pero_la_pasarela_dice_pendiente(self):
        self.get.return_value = self._pago_mp(status='pending')
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)

    def test_pago_de_otra_referencia_no_renueva(self):
        self.get.return_value = self._pago_mp(external_reference='otro')
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)

    def test_sin_red_no_da_500(self):
        self.get.side_effect = requests.ConnectionError('sin red')
        respuesta = self._retorno(self.params)
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(any(MENSAJE_PENDIENTE in m for m in self._mensajes(respuesta)))


class VerificarRazorpayTests(BasePagos):
    def setUp(self):
        super().setUp()
        self.pago = self._pago('razorpay', 'plink_1')
        self.get = mock.patch('empresas.pagos.requests.get').start()
        self.addCleanup(mock.patch.stopall)
        self.params = {'pasarela': 'razorpay', 'razorpay_payment_id': 'pay_1',
                       'razorpay_payment_link_id': 'plink_1', 'razorpay_payment_link_status': 'paid',
                       'razorpay_payment_link_reference_id': str(self.pago.codigo),
                       'razorpay_signature': 'x'}

    def _link(self, **cambios):
        datos = dict(id='plink_1', status='paid', amount_paid=1000, currency='USD',
                     reference_id=str(self.pago.codigo),
                     payments=[{'payment_id': 'pay_1', 'status': 'captured'}])
        datos.update(cambios)
        return _respuesta_json(datos)

    def test_link_pagado_renueva(self):
        self.get.return_value = self._link()
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), SuscripcionEmpresa.sumar_periodo(vencimiento, 'mensual'))
        self.pago.refresh_from_db()
        self.assertEqual((self.pago.estado, self.pago.id_pago), ('confirmado', 'pay_1'))
        self.assertEqual(self.get.call_args.args[0], 'https://api.razorpay.com/v1/payment_links/plink_1')
        self.assertEqual(self.get.call_args.kwargs['auth'], ('rzp_test_id', 'rzp_secret'))

    def test_link_sin_pagar_no_renueva(self):
        self.get.return_value = self._link(status='created', amount_paid=0, payments=None)
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)

    def test_pago_de_la_url_que_no_esta_en_el_link_no_renueva(self):
        self.get.return_value = self._link(payments=[{'payment_id': 'pay_otro', 'status': 'captured'}])
        vencimiento = self._vencimiento()
        self._retorno(self.params)
        self.assertEqual(self._vencimiento(), vencimiento)


class RetornoSinPasarelaTests(BasePagos):
    """Sin `pasarela` (o con PayPhone/Coinbase) se mantiene T7: pendiente, sin renovar."""

    def test_sin_pasarela_queda_pendiente(self):
        vencimiento = self._vencimiento()
        respuesta = self._retorno({})
        self.assertEqual(self._vencimiento(), vencimiento)
        self.assertTrue(any(MENSAJE_PENDIENTE in m for m in self._mensajes(respuesta)))

    def test_referencia_inexistente_queda_pendiente(self):
        vencimiento = self._vencimiento()
        respuesta = self._retorno({'pasarela': 'stripe', 'session_id': 'cs_no_existe'})
        self.assertEqual(self._vencimiento(), vencimiento)
        self.assertTrue(any(MENSAJE_PENDIENTE in m for m in self._mensajes(respuesta)))


class PasarelaApagadaTests(BasePagos):
    """3.9.15: el servidor no crea el checkout de una pasarela cuyo interruptor está apagado.

    La pantalla de pago ya la oculta, pero la URL `pagar/<metodo>/...` se puede escribir a mano.
    """

    MENSAJE = "Ese método de pago no está disponible por ahora. Elige otro."
    PASARELAS = ('stripe', 'paypal', 'payphone', 'mercadopago', 'coinbase', 'razorpay')

    def _pagar(self, metodo):
        return self.client.get(reverse('procesar_pago_saas', args=[metodo, self.plan.id, 'mensual']))

    def _apagar(self, *metodos):
        ConfiguracionSaaS.objects.filter(id=1).update(**{f'{m}_active': False for m in metodos})

    @mock.patch('empresas.views.PayPalHttpClient')
    @mock.patch('requests.post')
    @mock.patch('stripe.checkout.Session.create')
    def test_cada_pasarela_apagada_se_rechaza_sin_checkout_ni_pago(self, stripe_crear, post, paypal):
        self._apagar(*self.PASARELAS)
        for metodo in self.PASARELAS:
            with self.subTest(metodo=metodo):
                respuesta = self._pagar(metodo)
                self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
                self.assertEqual(self._mensajes(respuesta)[-1], self.MENSAJE)
        stripe_crear.assert_not_called()
        post.assert_not_called()
        paypal.assert_not_called()
        self.assertFalse(PagoSuscripcion.objects.exists())

    @mock.patch('stripe.checkout.Session.create')
    def test_solo_se_rechaza_la_que_esta_apagada(self, crear):
        crear.return_value = SimpleNamespace(id='cs_test_1', url='https://checkout.stripe.com/x')
        self._apagar('paypal')
        self.assertIn(self.MENSAJE, self._mensajes(self._pagar('paypal')))
        respuesta = self._pagar('stripe')
        self.assertRedirects(respuesta, 'https://checkout.stripe.com/x', fetch_redirect_response=False)
        self.assertEqual(PagoSuscripcion.objects.get().pasarela, 'stripe')

    def test_un_metodo_desconocido_sigue_con_su_mensaje(self):
        respuesta = self._pagar('bitcoin')
        self.assertIn("Método de pago no válido.", self._mensajes(respuesta))
        self.assertFalse(PagoSuscripcion.objects.exists())
