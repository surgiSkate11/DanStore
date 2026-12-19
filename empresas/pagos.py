"""Verificación de pagos de suscripción con cada pasarela (T8, S9).

Al volver del checkout, la URL solo sirve para *ubicar* el pago: lo que decide si se
renueva es lo que responde la pasarela cuando el servidor le pregunta con sus llaves.
Un pago está aprobado solo si la pasarela lo da por cobrado, por el monto y la moneda
guardados en el `PagoSuscripcion`, y si corresponde a ese pago (nuestro `codigo` o el id
del checkout).
"""
import copy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import requests
import stripe
from paypalcheckoutsdk.core import PayPalHttpClient as _PayPalHttpClientSDK, SandboxEnvironment
from paypalcheckoutsdk.orders import OrdersCaptureRequest, OrdersGetRequest

TIMEOUT_SEGUNDOS = 15
# El SDK de Stripe espera hasta 80 s por defecto: más que el timeout de gunicorn.
stripe.default_http_client = stripe.http_client.RequestsClient(timeout=TIMEOUT_SEGUNDOS)


def configurar_stripe():
    """Tiempo límite para toda llamada a Stripe (diagnóstico 10.6).

    El SDK espera 80 s por defecto, más que el límite de gunicorn. Se fija el
    cliente HTTP global, así que vale también para el checkout de empresas/views.py.
    Se llama una vez al iniciar la app (EmpresasConfig.ready).
    """
    stripe.default_http_client = stripe.RequestsClient(timeout=TIMEOUT_SEGUNDOS)


class PayPalHttpClient(_PayPalHttpClientSDK):
    """El PayPalHttpClient del SDK, con tiempo límite (diagnóstico 10.6).

    paypalhttp 1.0 define get_timeout() pero no lo usa: llama a requests.request
    sin `timeout`. execute() repite el de paypalhttp.HttpClient y agrega el límite.
    """

    def get_timeout(self):
        return TIMEOUT_SEGUNDOS

    def execute(self, request):
        copia = copy.deepcopy(request)
        if not hasattr(copia, 'headers'):
            copia.headers = {}
        for injector in self._injectors:
            injector(copia)

        data = None
        formatted_headers = self.format_headers(copia.headers)
        if 'user-agent' not in formatted_headers:
            copia.headers['user-agent'] = self.get_user_agent()
        if getattr(copia, 'body', None) is not None:
            raw_headers = copia.headers
            copia.headers = formatted_headers
            data = self.encoder.serialize_request(copia)
            copia.headers = self.map_headers(raw_headers, formatted_headers)

        respuesta = requests.request(
            method=copia.verb, url=self.environment.base_url + copia.path,
            headers=copia.headers, data=data, timeout=self.get_timeout(),
        )
        return self.parse_response(respuesta)

# Parámetro del retorno que trae el id del checkout guardado en `PagoSuscripcion.referencia`.
PARAMETRO_REFERENCIA = {
    'stripe': 'session_id',
    'paypal': 'token',
    'mercadopago': 'preference_id',
    'razorpay': 'razorpay_payment_link_id',
}


class PagoNoVerificable(Exception):
    """La pasarela no respondió o respondió algo que no se puede interpretar."""


@dataclass(frozen=True)
class ResultadoPago:
    aprobado: bool
    id_pago: str = ''
    motivo: str = ''


def referencia_en_retorno(pasarela, params):
    parametro = PARAMETRO_REFERENCIA.get(pasarela)
    return (params.get(parametro) or '').strip() if parametro else ''


def _centavos(valor):
    try:
        return int((Decimal(str(valor)) * 100).quantize(Decimal('1')))
    except (InvalidOperation, TypeError, ValueError):
        raise PagoNoVerificable(f"Monto no válido: {valor!r}")


def _resultado(pago, *, cobrado, centavos, moneda, codigo, id_pago):
    """Reglas comunes: cobrado, mismo monto, misma moneda y mismo pago."""
    if not cobrado:
        return ResultadoPago(False, motivo='la pasarela no lo da por cobrado')
    if centavos != _centavos(pago.monto):
        return ResultadoPago(False, motivo=f'monto distinto ({centavos} centavos)')
    if (moneda or '').upper() != pago.moneda.upper():
        return ResultadoPago(False, motivo=f'moneda distinta ({moneda})')
    if codigo != str(pago.codigo):
        return ResultadoPago(False, motivo='el pago no corresponde a esta referencia')
    if not id_pago:
        return ResultadoPago(False, motivo='la pasarela no devolvió el id del pago')
    return ResultadoPago(True, id_pago=str(id_pago))


def _verificar_stripe(pago, config, params):
    try:
        sesion = stripe.checkout.Session.retrieve(pago.referencia, api_key=config.stripe_secret_key)
    except stripe.error.StripeError as error:
        raise PagoNoVerificable(str(error))
    id_pago = getattr(sesion, 'payment_intent', None) or ''
    if not isinstance(id_pago, str):  # payment_intent expandido
        id_pago = getattr(id_pago, 'id', '')
    return _resultado(
        pago, cobrado=getattr(sesion, 'payment_status', None) == 'paid',
        centavos=getattr(sesion, 'amount_total', None) or 0,
        moneda=getattr(sesion, 'currency', ''),
        codigo=getattr(sesion, 'client_reference_id', None) or '', id_pago=id_pago,
    )


def cliente_paypal(config):
    # Sandbox, igual que el checkout (S9). Pasar a LiveEnvironment cuando se cobre de verdad.
    return PayPalHttpClient(SandboxEnvironment(
        client_id=config.paypal_client_id, client_secret=config.paypal_secret_key))


def _verificar_paypal(pago, config, params):
    cliente = cliente_paypal(config)
    try:
        orden = cliente.execute(OrdersGetRequest(pago.referencia)).result
        if orden.status == 'APPROVED':
            try:
                orden = cliente.execute(OrdersCaptureRequest(pago.referencia)).result
            except Exception:
                # Otro retorno pudo capturarla primero (ORDER_ALREADY_CAPTURED): se vuelve a
                # consultar y, si quedó COMPLETED, se aplica igual.
                orden = cliente.execute(OrdersGetRequest(pago.referencia)).result
    except Exception as error:  # el SDK lanza HttpError/IOError según el caso
        raise PagoNoVerificable(str(error))
    if orden.status != 'COMPLETED':
        return ResultadoPago(False, motivo=f'orden en estado {orden.status}')
    try:
        unidad = orden.purchase_units[0]
        captura = unidad.payments.captures[0]
        valor, moneda = captura.amount.value, captura.amount.currency_code
    except (AttributeError, IndexError, TypeError):
        raise PagoNoVerificable("Respuesta de PayPal sin captura")
    # La respuesta de la captura trae custom_id en la captura; la de GET, en la unidad.
    codigo = getattr(captura, 'custom_id', None) or getattr(unidad, 'custom_id', None) or ''
    return _resultado(
        pago, cobrado=captura.status == 'COMPLETED', centavos=_centavos(valor), moneda=moneda,
        codigo=codigo, id_pago=captura.id,
    )


def _get_json(url, **kwargs):
    try:
        respuesta = requests.get(url, timeout=TIMEOUT_SEGUNDOS, **kwargs)
    except requests.RequestException as error:
        raise PagoNoVerificable(str(error))
    if respuesta.status_code != 200:
        raise PagoNoVerificable(f"HTTP {respuesta.status_code}")
    try:
        return respuesta.json()
    except ValueError:
        raise PagoNoVerificable("Respuesta sin JSON")


def _verificar_mercadopago(pago, config, params):
    id_pago = (params.get('payment_id') or params.get('collection_id') or '').strip()
    if not id_pago.isdigit():
        raise PagoNoVerificable("Retorno sin payment_id")
    datos = _get_json(f"https://api.mercadopago.com/v1/payments/{id_pago}",
                      headers={'Authorization': f"Bearer {config.mercadopago_token}"})
    return _resultado(
        pago, cobrado=datos.get('status') == 'approved',
        centavos=_centavos(datos.get('transaction_amount')), moneda=datos.get('currency_id'),
        codigo=datos.get('external_reference') or '', id_pago=datos.get('id'),
    )


def _verificar_razorpay(pago, config, params):
    id_pago = (params.get('razorpay_payment_id') or '').strip()
    datos = _get_json(f"https://api.razorpay.com/v1/payment_links/{pago.referencia}",
                      auth=(config.razorpay_key_id, config.razorpay_key_secret))
    capturados = {p.get('payment_id') for p in (datos.get('payments') or [])
                  if p.get('status') == 'captured'}
    return _resultado(
        pago, cobrado=datos.get('status') == 'paid',
        centavos=datos.get('amount_paid') or 0, moneda=datos.get('currency'),
        codigo=datos.get('reference_id') or '',
        id_pago=id_pago if id_pago in capturados else '',
    )


VERIFICADORES = {
    'stripe': _verificar_stripe,
    'paypal': _verificar_paypal,
    'mercadopago': _verificar_mercadopago,
    'razorpay': _verificar_razorpay,
}


def verificar(pago, config, params):
    """Pregunta a la pasarela por `pago`. Lanza `PagoNoVerificable` si no se puede saber."""
    if config is None:
        raise PagoNoVerificable("Pasarelas sin configurar")
    verificador = VERIFICADORES.get(pago.pasarela)
    if verificador is None:
        raise PagoNoVerificable(f"Pasarela sin verificación: {pago.pasarela}")
    try:
        return verificador(pago, config, params)
    except PagoNoVerificable:
        raise
    except Exception as error:  # respuesta inesperada: nunca un 500 ni una renovación
        raise PagoNoVerificable(f"{type(error).__name__}: {error}")
