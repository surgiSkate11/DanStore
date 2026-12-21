"""Diagnóstico 9.3: logo, adjunto de ticket y comprobante se validan por su contenido real."""
import io
from decimal import Decimal

from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import ComprobantePagoSuscripcion, ConfiguracionSaaS, MensajeTicket, Plan, Ticket
from .testing import crear_empresa_con_dueno

ALMACEN_EN_MEMORIA = {
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}

MENSAJE_NO_IMAGEN = 'El archivo no es una imagen válida.'
MENSAJE_PESO_5MB = 'El archivo pesa más de 5 MB.'
MENSAJE_ADJUNTO = 'Solo se permiten archivos JPG, PDF, PNG, WEBP.'
PDF_VALIDO = b'%PDF-1.4\n' + b'0' * 64


def imagen(formato='PNG', relleno=0):
    """Imagen real de 2x2 px; `relleno` agrega bytes al final para inflar el tamaño."""
    salida = io.BytesIO()
    Image.new('RGB', (2, 2), 'red').save(salida, format=formato)
    return salida.getvalue() + b'\0' * relleno


def mensajes(respuesta):
    return [str(m) for m in get_messages(respuesta.wsgi_request)]


@override_settings(STORAGES=ALMACEN_EN_MEMORIA)
class LogoDeLaTiendaTests(TestCase):
    def setUp(self):
        self.empresa, dueno = crear_empresa_con_dueno('logos')
        self.empresa.logo = SimpleUploadedFile('anterior.png', imagen())
        self.empresa.save()
        self.logo_anterior = self.empresa.logo.name
        self.client.force_login(dueno)
        self.url = reverse('configuracion_tienda')

    def subir(self, nombre, contenido, **extra):
        datos = {'nombre_empresa': 'Nombre Nuevo', 'logo': SimpleUploadedFile(nombre, contenido), **extra}
        return self.client.post(self.url, datos)

    def assertRechazado(self, respuesta, mensaje):
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.assertIn(mensaje, mensajes(respuesta))
        self.empresa.refresh_from_db()
        self.assertEqual(self.empresa.logo.name, self.logo_anterior)
        self.assertNotEqual(self.empresa.nombre, 'Nombre Nuevo')

    def test_rechaza_un_archivo_que_no_es_imagen(self):
        self.assertRechazado(self.subir('logo.png', b'<?php echo "hola"; ?>'), MENSAJE_NO_IMAGEN)

    def test_rechaza_un_pdf_disfrazado_de_imagen(self):
        self.assertRechazado(self.subir('logo.jpg', PDF_VALIDO), MENSAJE_NO_IMAGEN)

    def test_rechaza_una_imagen_de_mas_de_5_mb(self):
        self.assertRechazado(self.subir('logo.png', imagen(relleno=5 * 1024 * 1024)), MENSAJE_PESO_5MB)

    def test_acepta_un_logo_y_usa_la_extension_real(self):
        respuesta = self.subir('logo.txt', imagen('PNG'))
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.empresa.refresh_from_db()
        self.assertTrue(self.empresa.logo.name.endswith('.png'))
        self.assertNotEqual(self.empresa.logo.name, self.logo_anterior)
        # Pulido T1: el nombre del negocio ya no se edita en este editor (solo en Perfil).
        self.assertNotEqual(self.empresa.nombre, 'Nombre Nuevo')

    def test_sin_logo_el_resto_de_la_configuracion_se_guarda(self):
        respuesta = self.client.post(self.url, {'landing_titulo': 'Título nuevo'})
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.empresa.refresh_from_db()
        self.assertEqual(self.empresa.landing_titulo, 'Título nuevo')
        self.assertEqual(self.empresa.logo.name, self.logo_anterior)


@override_settings(STORAGES=ALMACEN_EN_MEMORIA)
class AdjuntoDeCrearTicketTests(TestCase):
    def setUp(self):
        self.empresa, dueno = crear_empresa_con_dueno('soporte')
        self.client.force_login(dueno)
        self.url = reverse('crear_ticket')

    def enviar(self, nombre, contenido):
        return self.client.post(self.url, {
            'asunto': 'Ayuda', 'categoria': 'tecnico', 'mensaje': 'No me carga la página',
            'adjunto': SimpleUploadedFile(nombre, contenido),
        })

    def assertRechazado(self, respuesta, mensaje):
        self.assertIn(mensaje, mensajes(respuesta))
        self.assertFalse(Ticket.objects.exists())
        self.assertFalse(MensajeTicket.objects.exists())

    def test_rechaza_un_adjunto_que_no_es_imagen_ni_pdf(self):
        self.assertRechazado(self.enviar('captura.png', b'<script>alert(1)</script>'), MENSAJE_ADJUNTO)

    def test_rechaza_un_ejecutable_con_extension_pdf(self):
        self.assertRechazado(self.enviar('factura.pdf', b'MZ' + b'0' * 64), MENSAJE_ADJUNTO)

    def test_rechaza_un_gif(self):
        self.assertRechazado(self.enviar('animacion.gif', imagen('GIF')), MENSAJE_ADJUNTO)

    def test_rechaza_una_imagen_de_mas_de_5_mb(self):
        self.assertRechazado(self.enviar('captura.png', imagen(relleno=5 * 1024 * 1024)), MENSAJE_PESO_5MB)

    def test_acepta_un_pdf_y_una_imagen(self):
        for nombre, contenido, extension in [('doc.txt', PDF_VALIDO, '.pdf'), ('foto.bin', imagen('PNG'), '.png')]:
            with self.subTest(nombre=nombre):
                Ticket.objects.all().delete()
                self.enviar(nombre, contenido)
                mensaje = MensajeTicket.objects.get()
                self.assertTrue(mensaje.adjunto.name.endswith(extension))

    def test_sin_adjunto_el_ticket_se_crea_como_antes(self):
        self.client.post(self.url, {'asunto': 'Ayuda', 'categoria': 'tecnico', 'mensaje': 'Hola'})
        self.assertEqual(Ticket.objects.count(), 1)
        self.assertFalse(MensajeTicket.objects.get().adjunto)


@override_settings(STORAGES=ALMACEN_EN_MEMORIA)
class ComprobanteDePagoSigueValidadoTests(TestCase):
    """El comprobante ya se validaba por tipo real y tamaño; estas pruebas fijan que sigue así."""

    def setUp(self):
        ConfiguracionSaaS.objects.create(id=1)
        self.empresa, dueno = crear_empresa_con_dueno('pagos')
        self.plan = Plan.objects.create(nombre='Pro', precio_mensual=Decimal('10.00'))
        self.client.force_login(dueno)

    def enviar(self, nombre, contenido):
        return self.client.post(reverse('reportar_transferencia'), {
            'plan_id': str(self.plan.id), 'tipo_plan': 'mensual',
            'comprobante': SimpleUploadedFile(nombre, contenido),
        })

    def test_rechaza_texto_con_extension_de_imagen(self):
        respuesta = self.enviar('pago.png', b'<html>no soy una imagen</html>')
        self.assertIn('El comprobante debe ser una imagen o PDF (JPG, PNG, WEBP, GIF o PDF).', mensajes(respuesta))
        self.assertFalse(ComprobantePagoSuscripcion.objects.exists())
        self.assertFalse(Ticket.objects.exists())

    def test_rechaza_un_comprobante_de_mas_de_5_mb(self):
        respuesta = self.enviar('pago.png', imagen(relleno=5 * 1024 * 1024))
        self.assertIn('El comprobante pesa demasiado: el máximo es 5 MB.', mensajes(respuesta))
        self.assertFalse(ComprobantePagoSuscripcion.objects.exists())

    def test_acepta_una_imagen_real(self):
        self.enviar('pago.png', imagen('PNG'))
        self.assertEqual(ComprobantePagoSuscripcion.objects.get().tipo_contenido, 'image/png')
