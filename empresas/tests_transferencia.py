"""T9 (3.9.9, S10/B1): reportar un pago por transferencia nunca da 500 con datos inválidos."""
import shutil
import tempfile
from decimal import Decimal

from django.conf import settings
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import ConfiguracionSaaS, MensajeTicket, Plan, Ticket
from .testing import crear_empresa_con_dueno

MENSAJE_DATOS_INVALIDOS = "Elige un plan y si es mensual o anual antes de enviar el comprobante."


MEDIA_PRUEBAS = tempfile.mkdtemp(prefix='danstore_media_')


# El adjunto va a Cloudinary en producción; en las pruebas se guarda en una carpeta temporal.
@override_settings(
    STORAGES={**settings.STORAGES, 'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}},
    MEDIA_ROOT=MEDIA_PRUEBAS,
)
class ReportarPagoTransferenciaTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_PRUEBAS, ignore_errors=True)

    def setUp(self):
        ConfiguracionSaaS.objects.create(id=1)
        self.empresa, self.dueno = crear_empresa_con_dueno('transferencia')
        self.plan = Plan.objects.create(nombre='Pro', precio_mensual=Decimal('10.00'))
        self.client.force_login(self.dueno)

    def _enviar(self, **cambios):
        datos = {'plan_id': str(self.plan.id), 'tipo_plan': 'mensual', 'titular_cuenta': 'Ana',
                 'cedula_cuenta': '0102030405',
                 'comprobante': SimpleUploadedFile('comprobante.png', b'\x89PNG\r\n\x1a\n', content_type='image/png')}
        datos.update(cambios)
        datos = {clave: valor for clave, valor in datos.items() if valor is not None}
        return self.client.post(reverse('reportar_transferencia'), datos)

    def _rechazado(self, respuesta):
        self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
        self.assertIn(MENSAJE_DATOS_INVALIDOS, [str(m) for m in get_messages(respuesta.wsgi_request)])
        self.assertFalse(Ticket.objects.exists())
        self.assertFalse(MensajeTicket.objects.exists())

    def test_sin_tipo_de_plan_no_da_500_ni_crea_ticket(self):
        self._rechazado(self._enviar(tipo_plan=None))

    def test_tipo_de_plan_desconocido_no_crea_ticket(self):
        self._rechazado(self._enviar(tipo_plan='semanal'))

    def test_plan_no_numerico_no_da_500_ni_crea_ticket(self):
        self._rechazado(self._enviar(plan_id='abc'))

    def test_plan_inexistente_no_crea_ticket(self):
        self._rechazado(self._enviar(plan_id='999999'))

    def test_datos_validos_crean_el_ticket_con_el_comprobante(self):
        respuesta = self._enviar(tipo_plan='anual')
        self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
        ticket = Ticket.objects.get()
        self.assertEqual((ticket.empresa, ticket.categoria, ticket.prioridad),
                         (self.empresa, 'facturacion', 'alta'))
        self.assertIn('Plan Pro (ANUAL)', ticket.asunto)
        self.assertTrue(MensajeTicket.objects.get(ticket=ticket).adjunto)

    def test_sin_comprobante_sigue_el_mensaje_de_antes(self):
        respuesta = self._enviar(comprobante=None)
        self.assertIn("Debe seleccionar un plan y adjuntar el comprobante de transferencia.",
                      [str(m) for m in get_messages(respuesta.wsgi_request)])
        self.assertFalse(Ticket.objects.exists())
