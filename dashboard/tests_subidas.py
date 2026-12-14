"""Diagnóstico 9.3: el adjunto con el que el soporte responde un ticket se valida por su contenido."""
import io

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from empresas.models import MensajeTicket, Ticket
from empresas.testing import crear_empresa_con_dueno

ALMACEN_EN_MEMORIA = {
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}

MENSAJE_ADJUNTO = 'Solo se permiten archivos JPG, PDF, PNG, WEBP.'
PDF_VALIDO = b'%PDF-1.4\n' + b'0' * 64


def imagen(formato='PNG', relleno=0):
    salida = io.BytesIO()
    Image.new('RGB', (2, 2), 'red').save(salida, format=formato)
    return salida.getvalue() + b'\0' * relleno


@override_settings(STORAGES=ALMACEN_EN_MEMORIA)
class RespuestaDeSoporteConAdjuntoTests(TestCase):
    def setUp(self):
        empresa, dueno = crear_empresa_con_dueno('cliente')
        self.ticket = Ticket.objects.create(empresa=empresa, usuario=dueno, asunto='Ayuda', estado='abierto')
        admin = User.objects.create_superuser('soporte', 'soporte@example.com', 'Clave-prueba-123')
        self.client.force_login(admin)
        self.url = f"{reverse('saas_tickets')}?id={self.ticket.id}"

    def responder(self, nombre, contenido, mensaje='Ya lo revisamos', **extra):
        datos = {'mensaje': mensaje, 'adjunto': SimpleUploadedFile(nombre, contenido), **extra}
        return self.client.post(self.url, datos)

    def assertRechazado(self, respuesta, mensaje):
        self.assertIn(mensaje, [str(m) for m in get_messages(respuesta.wsgi_request)])
        self.assertFalse(MensajeTicket.objects.exists())
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.estado, 'abierto')

    def test_rechaza_un_adjunto_que_no_es_imagen_ni_pdf(self):
        self.assertRechazado(self.responder('solucion.pdf', b'MZ' + b'0' * 64), MENSAJE_ADJUNTO)

    def test_rechaza_un_adjunto_falso_aunque_se_cambie_el_estado(self):
        respuesta = self.responder('captura.png', b'<script>1</script>', estado='resuelto')
        self.assertRechazado(respuesta, MENSAJE_ADJUNTO)

    def test_rechaza_un_adjunto_de_mas_de_5_mb(self):
        self.assertRechazado(self.responder('captura.png', imagen(relleno=5 * 1024 * 1024)),
                             'El archivo pesa más de 5 MB.')

    def test_acepta_un_pdf_y_una_imagen(self):
        for nombre, contenido, extension in [('guia.txt', PDF_VALIDO, '.pdf'), ('captura.bin', imagen('PNG'), '.png')]:
            with self.subTest(nombre=nombre):
                MensajeTicket.objects.all().delete()
                self.responder(nombre, contenido)
                mensaje = MensajeTicket.objects.get()
                self.assertTrue(mensaje.es_staff)
                self.assertTrue(mensaje.adjunto.name.endswith(extension))

    def test_responder_sin_adjunto_funciona_como_antes(self):
        self.client.post(self.url, {'mensaje': 'Hola', 'estado': 'resuelto'})
        self.assertEqual(MensajeTicket.objects.get().mensaje, 'Hola')
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.estado, 'resuelto')
