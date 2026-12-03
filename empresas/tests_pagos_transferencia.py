"""S11 (T10, 3.9.11): cada comprobante de transferencia queda como pago pendiente.

Convive con `PagoSuscripcion` (pagos con pasarela, `tests_pagos.py`) y con la validación de B1
(`tests_transferencia.py`): aquí solo se prueba el registro del pago y lo que el dueño ve.
"""
import os
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import UserProfile
from .models import ConfiguracionSaaS, MensajeTicket, PagoSuscripcion, PagoTransferencia, Plan, Ticket
from .testing import crear_empresa_con_dueno
from .views import PLAN_ID_MAXIMO, TAMANO_MAX_COMPROBANTE

PNG_VALIDO = b'\x89PNG\r\n\x1a\n' + b'0' * 64
PDF_VALIDO = b'%PDF-1.4\n' + b'0' * 64
MENSAJE_B1 = "Elige un plan y si es mensual o anual antes de enviar el comprobante."
MENSAJE_SIN_DATOS = "Debe seleccionar un plan y adjuntar el comprobante de transferencia."


def almacenamiento_de_prueba(directorio):
    """Ajustes para que los comprobantes se guarden en una carpeta temporal y no en Cloudinary."""
    storages = {nombre: dict(valor) for nombre, valor in settings.STORAGES.items()}
    storages['default'] = {'BACKEND': 'django.core.files.storage.FileSystemStorage'}
    return override_settings(MEDIA_ROOT=directorio, STORAGES=storages)


def comprobante(nombre='comprobante.png', contenido=PNG_VALIDO, tipo='image/png'):
    return SimpleUploadedFile(nombre, contenido, content_type=tipo)


class ReportarTransferenciaRegistraPagoTests(TestCase):
    """Cada comprobante queda como pago pendiente; los datos inválidos no crean nada (B1 de main)."""

    def setUp(self):
        media = tempfile.mkdtemp()
        ajustes = almacenamiento_de_prueba(media)
        ajustes.enable()
        self.addCleanup(shutil.rmtree, media, True)
        self.addCleanup(ajustes.disable)
        # Empresa suspendida por falta de pago (el caso real de quien reporta una transferencia).
        self.empresa, self.dueno = crear_empresa_con_dueno('transf', suscripcion=False)
        self.plan = Plan.objects.create(nombre='Pro', precio_mensual='10.50', precio_anual='99.90')
        self.url = reverse('reportar_transferencia')
        self.client.force_login(self.dueno)

    def datos(self, **cambios):
        datos = {
            'plan_id': self.plan.id, 'tipo_plan': 'mensual',
            'titular_cuenta': 'Juan Pérez', 'cedula_cuenta': '0999999999',
            'comprobante': comprobante(),
        }
        datos.update(cambios)
        return {k: v for k, v in datos.items() if v is not None}

    def conteos(self):
        return PagoTransferencia.objects.count(), Ticket.objects.count(), MensajeTicket.objects.count()

    def textos(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def test_la_ruta_cuelga_de_pagar_para_que_el_middleware_la_deje_pasar_a_una_empresa_suspendida(self):
        self.assertTrue(self.url.startswith('/empresa/pagar/'))

    def test_dueno_suspendido_reporta_y_queda_un_pago_pendiente_con_su_ticket(self):
        respuesta = self.client.post(self.url, self.datos(), follow=True)
        self.assertEqual(respuesta.redirect_chain[-1][0], reverse('cuenta_suspendida'))
        self.assertEqual(self.conteos(), (1, 1, 1))
        pago = PagoTransferencia.objects.get()
        self.assertEqual(pago.empresa, self.empresa)
        self.assertEqual(pago.plan, self.plan)
        self.assertEqual(pago.tipo_plan, 'mensual')
        self.assertEqual(pago.monto, Decimal('10.50'))
        self.assertEqual(pago.titular, 'Juan Pérez')
        self.assertEqual(pago.cedula, '0999999999')
        self.assertEqual(pago.estado, 'pendiente')
        self.assertEqual(pago.creado_por, self.dueno)
        self.assertIsNone(pago.revisado_por)
        self.assertIsNone(pago.revisado_en)
        self.assertTrue(pago.comprobante.name)
        ticket = Ticket.objects.get()
        self.assertEqual(pago.ticket, ticket)
        self.assertEqual(ticket.empresa, self.empresa)
        self.assertEqual(ticket.categoria, 'facturacion')
        self.assertEqual(ticket.mensajes.get().adjunto.name, pago.comprobante.name)
        self.assertTrue(any('Comprobante enviado' in t for t in self.textos(respuesta)))

    def test_el_monto_anual_sale_del_precio_anual_y_no_cambia_si_el_plan_cambia_despues(self):
        self.client.post(self.url, self.datos(tipo_plan='anual'))
        Plan.objects.filter(pk=self.plan.pk).update(precio_anual='500.00')
        pago = PagoTransferencia.objects.get()
        self.assertEqual(pago.tipo_plan, 'anual')
        self.assertEqual(pago.monto, Decimal('99.90'))

    def test_acepta_pdf(self):
        self.client.post(self.url, self.datos(comprobante=comprobante('pago.pdf', PDF_VALIDO, 'application/pdf')))
        self.assertEqual(PagoTransferencia.objects.count(), 1)

    def test_el_pago_reportado_no_crea_ni_renueva_la_suscripcion(self):
        self.client.post(self.url, self.datos())
        self.empresa.refresh_from_db()
        self.assertFalse(hasattr(self.empresa, 'suscripcion'))

    def assertRechazado(self, respuesta, mensaje):
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta['Location'], reverse('cuenta_suspendida'))
        self.assertEqual(self.conteos(), (0, 0, 0))
        self.assertIn(mensaje, self.textos(respuesta))

    def test_sin_tipo_plan_no_crea_nada_ni_da_500(self):
        self.assertRechazado(self.client.post(self.url, self.datos(tipo_plan=None)), MENSAJE_B1)

    def test_tipo_plan_invalido_no_crea_nada(self):
        self.assertRechazado(self.client.post(self.url, self.datos(tipo_plan='semanal')), MENSAJE_B1)

    def test_plan_id_no_numerico_no_crea_nada_ni_da_500(self):
        self.assertRechazado(self.client.post(self.url, self.datos(plan_id='abc')), MENSAJE_B1)

    def test_plan_inexistente_no_crea_nada_ni_da_404(self):
        self.assertRechazado(self.client.post(self.url, self.datos(plan_id=99999)), MENSAJE_B1)

    def test_sin_plan_no_crea_nada(self):
        self.assertRechazado(self.client.post(self.url, self.datos(plan_id=None)), MENSAJE_SIN_DATOS)

    def test_sin_comprobante_no_crea_nada(self):
        self.assertRechazado(self.client.post(self.url, self.datos(comprobante=None)), MENSAJE_SIN_DATOS)

    def test_titular_y_cedula_largos_se_recortan_sin_error(self):
        self.client.post(self.url, self.datos(titular_cuenta='x' * 500, cedula_cuenta='9' * 100))
        pago = PagoTransferencia.objects.get()
        self.assertEqual(len(pago.titular), 150)
        self.assertEqual(len(pago.cedula), 20)

    def test_sin_titular_ni_cedula_usa_no_especificado(self):
        self.client.post(self.url, self.datos(titular_cuenta=None, cedula_cuenta=None))
        pago = PagoTransferencia.objects.get()
        self.assertEqual((pago.titular, pago.cedula), ('No especificado', 'No especificado'))

    def test_get_no_crea_nada(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.conteos(), (0, 0, 0))

    def test_un_empleado_no_puede_reportar(self):
        empleado = User.objects.create_user('empleado_transf', password='Clave-prueba-123')
        UserProfile.objects.update_or_create(user=empleado, defaults={'empresa': self.empresa, 'rol': 'employee'})
        self.client.force_login(empleado)
        respuesta = self.client.post(self.url, self.datos())
        self.assertIn(respuesta.status_code, (302, 403))
        self.assertEqual(self.conteos(), (0, 0, 0))


class PantallaPagoEstadoDelComprobanteTests(TestCase):
    """La pantalla de pago informa del comprobante: en revisión o rechazado con su motivo."""

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('pantalla-transf', suscripcion=False)
        self.plan = Plan.objects.create(nombre='Plan Oro', precio_mensual='10.00', precio_anual='100.00')
        self.config = ConfiguracionSaaS.objects.create(transferencia_active=True, banco_pichincha='Cta. 123')
        self.client.force_login(self.dueno)

    def pago(self, empresa=None, **campos):
        datos = dict(
            empresa=empresa or self.empresa, plan=self.plan, tipo_plan='mensual', monto='10.00',
            titular='Juan', cedula='0999999999', comprobante='pagos/comprobantes/x.png',
            creado_por=self.dueno,
        )
        datos.update(campos)
        return PagoTransferencia.objects.create(**datos)

    def pagina(self):
        respuesta = self.client.get(reverse('cuenta_suspendida'))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()

    def test_con_un_pago_pendiente_avisa_que_esta_en_revision(self):
        pago = self.pago()
        html = self.pagina()
        self.assertIn('Tu comprobante está en revisión', html)
        self.assertIn('Plan Oro', html)
        self.assertIn(timezone.localtime(pago.creado_en).strftime('%d/%m/%Y'), html)

    def test_sin_pagos_no_muestra_ningun_aviso(self):
        html = self.pagina()
        self.assertNotIn('Tu comprobante está en revisión', html)
        self.assertNotIn('Tu comprobante fue rechazado', html)

    def test_con_el_ultimo_pago_rechazado_muestra_el_motivo(self):
        self.pago(estado='rechazado', motivo_rechazo='La imagen no se lee')
        html = self.pagina()
        self.assertIn('Tu comprobante fue rechazado', html)
        self.assertIn('La imagen no se lee', html)
        self.assertNotIn('Tu comprobante está en revisión', html)

    def test_un_pago_nuevo_pendiente_reemplaza_el_aviso_del_rechazo(self):
        viejo = self.pago(estado='rechazado', motivo_rechazo='Borroso')
        PagoTransferencia.objects.filter(pk=viejo.pk).update(creado_en=timezone.now() - timedelta(days=1))
        self.pago()
        html = self.pagina()
        self.assertIn('Tu comprobante está en revisión', html)
        self.assertNotIn('Borroso', html)

    def test_un_rechazo_viejo_no_se_muestra_si_el_ultimo_pago_fue_aprobado(self):
        viejo = self.pago(estado='rechazado', motivo_rechazo='Borroso')
        PagoTransferencia.objects.filter(pk=viejo.pk).update(creado_en=timezone.now() - timedelta(days=2))
        self.pago(estado='aprobado')
        html = self.pagina()
        self.assertNotIn('Borroso', html)
        self.assertNotIn('Tu comprobante está en revisión', html)

    def test_no_muestra_los_pagos_de_otra_empresa(self):
        otra, _ = crear_empresa_con_dueno('otra-transf')
        self.pago(empresa=otra)
        self.pago(empresa=otra, estado='rechazado', motivo_rechazo='Motivo ajeno')
        html = self.pagina()
        self.assertNotIn('Tu comprobante está en revisión', html)
        self.assertNotIn('Motivo ajeno', html)


class PantallaPagoOfreceCadaPasarelaSegunSuInterruptorTests(TestCase):
    """Una pasarela se ofrece solo si su interruptor `<nombre>_active` está encendido en ConfiguracionSaaS."""

    PASARELAS = ('stripe', 'paypal', 'payphone', 'mercadopago', 'coinbase', 'razorpay')

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('interruptores', suscripcion=False)
        Plan.objects.create(nombre='Pro', precio_mensual='10.00', precio_anual='100.00')
        self.client.force_login(self.dueno)

    def pagina(self):
        return self.client.get(reverse('cuenta_suspendida')).content.decode()

    def test_con_todos_los_interruptores_apagados_no_se_ofrece_ninguna(self):
        ConfiguracionSaaS.objects.create(transferencia_active=True)
        html = self.pagina()
        for metodo in self.PASARELAS:
            self.assertNotIn(f"procesarPago('{metodo}')", html)
        self.assertIn('mostrarTransferencia()', html)

    def test_cada_pasarela_aparece_sola_cuando_se_enciende_su_interruptor(self):
        for metodo in self.PASARELAS:
            with self.subTest(metodo=metodo):
                ConfiguracionSaaS.objects.all().delete()
                ConfiguracionSaaS.objects.create(**{f'{metodo}_active': True})
                html = self.pagina()
                for otro in self.PASARELAS:
                    self.assertEqual(f"procesarPago('{otro}')" in html, otro == metodo, otro)

    def test_con_todos_los_interruptores_encendidos_se_ofrecen_todas(self):
        ConfiguracionSaaS.objects.create(**{f'{m}_active': True for m in self.PASARELAS})
        html = self.pagina()
        for metodo in self.PASARELAS:
            self.assertIn(f"procesarPago('{metodo}')", html)


class ReportarTransferenciaValidaElComprobanteTests(TestCase):
    """B1 ampliado (L30): tamaño, tipo real del archivo, superadmin sin empresa y plan_id fuera de rango.

    Ante cualquier rechazo no se crea nada: ni pago, ni ticket, ni mensaje, ni archivo guardado.
    """

    MENSAJE_TIPO = "El comprobante debe ser una imagen o PDF (JPG, PNG, WEBP, GIF o PDF)."
    MENSAJE_PESO = "El comprobante pesa demasiado: el máximo es 5 MB."
    MENSAJE_SIN_EMPRESA = "Tu usuario no pertenece a ninguna empresa, así que no puede reportar pagos."

    def setUp(self):
        self.media = tempfile.mkdtemp()
        ajustes = almacenamiento_de_prueba(self.media)
        ajustes.enable()
        self.addCleanup(shutil.rmtree, self.media, True)
        self.addCleanup(ajustes.disable)
        self.empresa, self.dueno = crear_empresa_con_dueno('valida-comprobante', suscripcion=False)
        self.plan = Plan.objects.create(nombre='Pro', precio_mensual='10.00', precio_anual='100.00')
        self.url = reverse('reportar_transferencia')
        self.client.force_login(self.dueno)

    def enviar(self, archivo=None, **cambios):
        datos = {'plan_id': self.plan.id, 'tipo_plan': 'mensual', 'titular_cuenta': 'Ana',
                 'cedula_cuenta': '0999999999', 'comprobante': archivo or comprobante()}
        datos.update(cambios)
        return self.client.post(self.url, datos)

    def textos(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def archivos_guardados(self):
        return [f for _, _, archivos in os.walk(self.media) for f in archivos]

    def assertNadaCreado(self):
        self.assertEqual(
            (PagoTransferencia.objects.count(), Ticket.objects.count(), MensajeTicket.objects.count()), (0, 0, 0))
        self.assertEqual(self.archivos_guardados(), [])

    def assertRechazado(self, respuesta, mensaje, destino='cuenta_suspendida'):
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta['Location'], reverse(destino))
        self.assertIn(mensaje, self.textos(respuesta))
        self.assertNadaCreado()

    # --- 5 MB ---

    def test_mas_de_5_mb_se_rechaza(self):
        grande = comprobante('grande.png', PNG_VALIDO + b'0' * TAMANO_MAX_COMPROBANTE)
        self.assertRechazado(self.enviar(grande), self.MENSAJE_PESO)

    def test_exactamente_5_mb_se_acepta(self):
        justo = comprobante('justo.png', PNG_VALIDO + b'0' * (TAMANO_MAX_COMPROBANTE - len(PNG_VALIDO)))
        self.enviar(justo)
        self.assertEqual(PagoTransferencia.objects.count(), 1)

    # --- tipo real ---

    def test_ejecutable_se_rechaza(self):
        self.assertRechazado(self.enviar(comprobante('virus.exe', b'MZ' + b'0' * 64, 'application/octet-stream')),
                             self.MENSAJE_TIPO)

    def test_png_con_contenido_html_se_rechaza(self):
        self.assertRechazado(self.enviar(comprobante('foto.png', b'<html>no soy una imagen</html>')),
                             self.MENSAJE_TIPO)

    def test_pdf_con_contenido_de_png_se_rechaza(self):
        self.assertRechazado(self.enviar(comprobante('pago.pdf', PNG_VALIDO, 'application/pdf')), self.MENSAJE_TIPO)

    def test_webp_sin_la_marca_webp_se_rechaza(self):
        self.assertRechazado(self.enviar(comprobante('foto.webp', b'RIFF\x00\x00\x00\x00WAVE' + b'0' * 32)),
                             self.MENSAJE_TIPO)

    def test_archivo_sin_extension_se_rechaza(self):
        self.assertRechazado(self.enviar(comprobante('comprobante', PNG_VALIDO)), self.MENSAJE_TIPO)

    def test_los_formatos_permitidos_se_aceptan(self):
        permitidos = [
            ('a.jpg', b'\xff\xd8\xff\xe0' + b'0' * 32), ('a.jpeg', b'\xff\xd8\xff\xe0' + b'0' * 32),
            ('a.png', PNG_VALIDO), ('a.gif', b'GIF89a' + b'0' * 32),
            ('a.webp', b'RIFF\x00\x00\x00\x00WEBP' + b'0' * 32), ('a.PDF', PDF_VALIDO),
        ]
        for nombre, contenido in permitidos:
            with self.subTest(nombre=nombre):
                self.enviar(comprobante(nombre, contenido))
        self.assertEqual(PagoTransferencia.objects.count(), len(permitidos))

    def test_el_archivo_rechazado_no_deja_nada_aunque_los_demas_datos_sean_validos(self):
        self.enviar(comprobante('virus.exe', b'MZ' + b'0' * 64))
        self.assertNadaCreado()

    # --- superadmin sin empresa ---

    def test_superadmin_sin_empresa_recibe_un_mensaje_y_no_un_500(self):
        superadmin = User.objects.create_superuser('super_transf', 's@example.com', 'Clave-prueba-123')
        self.client.force_login(superadmin)
        self.assertRechazado(self.enviar(), self.MENSAJE_SIN_EMPRESA, destino='dashboard_router')

    # --- plan_id fuera de rango ---

    def test_plan_id_fuera_de_rango_es_un_plan_invalido(self):
        # Postgres no acepta un id que no cabe en la columna y da DataError (un 500);
        # SQLite responde "no existe". Se imita Postgres para que la prueba lo detecte.
        from django.db import DataError
        filtrar = Plan.objects.filter

        def filtrar_como_postgres(*args, **kwargs):
            plan_id = kwargs.get('id')
            if plan_id is not None and str(plan_id).isdigit() and int(plan_id) > PLAN_ID_MAXIMO:
                raise DataError('integer out of range')
            return filtrar(*args, **kwargs)

        with mock.patch.object(Plan.objects, 'filter', side_effect=filtrar_como_postgres):
            for plan_id in ('0', str(PLAN_ID_MAXIMO + 1), '99999999999999999999'):
                with self.subTest(plan_id=plan_id):
                    self.assertRechazado(self.enviar(plan_id=plan_id), MENSAJE_B1)

    def test_plan_id_negativo_es_un_plan_invalido(self):
        self.assertRechazado(self.enviar(plan_id='-1'), MENSAJE_B1)


class ProcesarPagoRechazaPasarelaApagadaTests(TestCase):
    """`procesar_pago_saas` solo crea un checkout si el interruptor `<nombre>_active` está encendido."""

    PASARELAS = ('stripe', 'paypal', 'payphone', 'mercadopago', 'coinbase', 'razorpay')
    MENSAJE = "Este medio de pago no está activado. Elige otro método de pago."

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('apagadas', suscripcion=False)
        self.plan = Plan.objects.create(nombre='Pro', precio_mensual='10.00', precio_anual='100.00')
        # Con credenciales pero sin ningún interruptor encendido.
        self.config = ConfiguracionSaaS.objects.create(
            id=1, stripe_secret_key='sk_test_x', paypal_client_id='id', paypal_secret_key='secreto',
            payphone_token='token', mercadopago_token='token', coinbase_api_key='clave',
            razorpay_key_id='id', razorpay_key_secret='secreto',
        )
        self.client.force_login(self.dueno)

    def pagar(self, metodo, tipo_plan='mensual'):
        return self.client.get(reverse('procesar_pago_saas', args=[metodo, self.plan.id, tipo_plan]))

    def test_una_pasarela_apagada_se_rechaza_sin_checkout_ni_pago_pendiente(self):
        with mock.patch('empresas.views.requests') as requests, \
                mock.patch('empresas.views.stripe') as stripe, \
                mock.patch('empresas.views.PayPalHttpClient') as paypal:
            for metodo in self.PASARELAS:
                with self.subTest(metodo=metodo):
                    respuesta = self.pagar(metodo)
                    self.assertEqual(respuesta.status_code, 302)
                    self.assertEqual(respuesta['Location'], reverse('cuenta_suspendida'))
                    self.assertEqual([str(m) for m in get_messages(respuesta.wsgi_request)][-1], self.MENSAJE)
            requests.post.assert_not_called()
            stripe.checkout.Session.create.assert_not_called()
            paypal.assert_not_called()
        self.assertEqual(PagoSuscripcion.objects.count(), 0)

    def test_solo_se_rechaza_la_que_esta_apagada(self):
        ConfiguracionSaaS.objects.update(stripe_active=True)
        with mock.patch('stripe.checkout.Session.create') as crear:
            crear.return_value = SimpleNamespace(id='cs_1', url='https://checkout.stripe.com/x')
            respuesta = self.pagar('stripe')
            self.assertRedirects(respuesta, 'https://checkout.stripe.com/x', fetch_redirect_response=False)
        self.assertEqual(PagoSuscripcion.objects.count(), 1)
        with mock.patch('empresas.views.requests') as requests:
            respuesta = self.pagar('mercadopago')
            self.assertEqual(respuesta['Location'], reverse('cuenta_suspendida'))
            requests.post.assert_not_called()
        self.assertEqual(PagoSuscripcion.objects.count(), 1)

    def test_un_metodo_desconocido_sigue_con_su_mensaje(self):
        respuesta = self.pagar('bitcoin')
        self.assertEqual(respuesta['Location'], reverse('cuenta_suspendida'))
        self.assertIn("Método de pago no válido.", [str(m) for m in get_messages(respuesta.wsgi_request)])
        self.assertEqual(PagoSuscripcion.objects.count(), 0)

    def test_sin_configuracion_sigue_el_mensaje_de_antes(self):
        ConfiguracionSaaS.objects.all().delete()
        respuesta = self.pagar('stripe')
        self.assertIn("Las pasarelas de pago no están configuradas en el sistema SaaS.",
                      [str(m) for m in get_messages(respuesta.wsgi_request)])
