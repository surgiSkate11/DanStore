"""Compra robusta T1e (S1, S3): QR de pago gratuito del negocio (Deuna, banco), imagen opcional del dueño."""
import io

from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from empresas.models import AjustesTienda, CuentaBancaria
from empresas.testing import crear_empresa_con_dueno

ALMACEN_EN_MEMORIA = {
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
CLAVE = 'Clave-prueba-123'


def imagen(formato='PNG', relleno=0):
    salida = io.BytesIO()
    Image.new('RGB', (4, 4), 'black').save(salida, format=formato)
    return salida.getvalue() + b'\0' * relleno


def mensajes(respuesta):
    return [str(m) for m in get_messages(respuesta.wsgi_request)][-1:]


@override_settings(STORAGES=ALMACEN_EN_MEMORIA)
class QrPagoTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('panaderia')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('tienda-b')
        self.client.force_login(self.dueno)
        self.url = reverse('cuentas_bancarias')

    def subir(self, nombre='qr.png', contenido=None, cliente=None):
        archivo = SimpleUploadedFile(nombre, imagen() if contenido is None else contenido)
        return (cliente or self.client).post(self.url, {'accion': 'guardar_qr', 'qr_pago': archivo})

    def qr(self, empresa=None):
        return AjustesTienda.de(empresa or self.empresa).qr_pago

    def test_el_dueno_sube_su_qr_con_la_extension_real(self):
        respuesta = self.subir('mi-qr.txt')
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.assertEqual(mensajes(respuesta), ['QR de pago guardado.'])
        self.assertTrue(self.qr().name.endswith('.png'))
        self.assertFalse(self.qr(self.otra))

    def test_rechaza_lo_que_no_es_una_imagen(self):
        respuesta = self.subir(contenido=b'<?php echo 1; ?>')
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.assertEqual(mensajes(respuesta), ['El archivo no es una imagen válida.'])
        self.assertFalse(self.qr())

    def test_rechaza_una_imagen_de_mas_de_5_mb_y_conserva_la_anterior(self):
        self.subir()
        anterior = self.qr().name
        respuesta = self.subir(contenido=imagen(relleno=5 * 1024 * 1024))
        self.assertEqual(mensajes(respuesta), ['El archivo pesa más de 5 MB.'])
        self.assertEqual(self.qr().name, anterior)

    def test_sin_archivo_avisa_y_no_cambia_nada(self):
        respuesta = self.client.post(self.url, {'accion': 'guardar_qr'})
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.assertEqual(mensajes(respuesta), ['Elige la imagen de tu QR de pago.'])
        self.assertFalse(self.qr())

    def test_reemplazar_deja_solo_el_qr_nuevo(self):
        self.subir()
        primero = self.qr()
        nombre_viejo, almacen = primero.name, primero.storage
        self.subir('otro.png')
        self.assertNotEqual(self.qr().name, nombre_viejo)
        self.assertFalse(almacen.exists(nombre_viejo))

    def test_quitar_borra_el_qr(self):
        self.subir()
        respuesta = self.client.post(self.url, {'accion': 'quitar_qr'})
        self.assertEqual(mensajes(respuesta), ['QR de pago quitado.'])
        self.assertFalse(self.qr())

    def test_la_pagina_muestra_el_formulario_y_el_qr_actual(self):
        pagina = self.client.get(self.url)
        self.assertContains(pagina, 'QR de pago')
        self.assertContains(pagina, 'name="qr_pago"')
        self.subir()
        pagina = self.client.get(self.url)
        self.assertContains(pagina, self.qr().url)
        self.assertContains(pagina, 'Quitar QR')

    def test_otra_empresa_no_toca_el_qr_de_la_primera(self):
        self.subir()
        ajeno = Client()
        ajeno.force_login(self.dueno_otra)
        ajeno.post(self.url, {'accion': 'quitar_qr'})
        self.assertTrue(self.qr())

    def test_sin_sesion_no_sube_nada(self):
        respuesta = self.subir(cliente=Client())
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(self.qr())

    def test_agregar_una_cuenta_sigue_funcionando_sin_el_campo_accion(self):
        respuesta = self.client.post(self.url, {
            'banco': 'Banco Guayaquil', 'tipo': 'corriente', 'numero': '0012345678',
            'titular': 'Tienda Ana', 'activa': 'on'})
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.assertEqual(CuentaBancaria.objects.filter(empresa=self.empresa).count(), 1)
