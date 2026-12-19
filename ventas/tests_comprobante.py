"""Sprint 1 / T4 (3.13.0): subida del comprobante de transferencia (S5, S6, S9, S10).

Las pruebas guardan los archivos en un MEDIA_ROOT temporal con FileSystemStorage (nunca Cloudinary) y
generan las imágenes en memoria con Pillow.
"""
import os
import re
import shutil
import tempfile
import uuid
from decimal import Decimal
from io import BytesIO
from unittest import mock

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from PIL import Image, PngImagePlugin

from empresas.models import CuentaBancaria
from empresas.testing import crear_empresa_con_dueno
from ventas.models import ComprobantePago, Venta
from ventas.tests_pedido_publico import IP, PedidoBase

MB = 1024 * 1024
MENSAJE_FORMATO = 'El archivo no es una imagen válida. Sube una foto JPG, PNG o WEBP.'
MENSAJE_TAMANO = 'La imagen pesa más de 5 MB. Sube una más liviana.'
MENSAJE_PIXELES = 'La imagen es demasiado grande (más de 25 megapíxeles). Sube una foto más pequeña.'
MENSAJE_MONTO = 'Escribe un monto mayor a cero.'
NOMBRE_ALEATORIO = re.compile(r'^comprobantes/\d{4}/\d{2}/[0-9a-f]{32}\.(png|jpg|webp)$')


def imagen_bytes(formato='PNG', tamano=(40, 30)):
    buffer = BytesIO()
    Image.new('RGB', tamano, (200, 30, 30)).save(buffer, format=formato)
    return buffer.getvalue()


def imagen_ruidosa_bytes(formato='JPEG', lado=120):
    """Imagen con ruido aleatorio: comprime poco, así un corte a la mitad pierde datos reales."""
    buffer = BytesIO()
    Image.frombytes('RGB', (lado, lado), os.urandom(lado * lado * 3)).save(buffer, format=formato, quality=90)
    return buffer.getvalue()


def imagen_mpo_bytes():
    """JPEG de varias imágenes (MPO), como el que guardan algunos teléfonos."""
    buffer = BytesIO()
    primera = Image.new('RGB', (40, 30), (10, 120, 200))
    primera.save(buffer, format='MPO', save_all=True, append_images=[Image.new('RGB', (40, 30), (200, 10, 10))])
    return buffer.getvalue()


def archivo(nombre='transferencia.png', contenido=None, content_type='image/png'):
    return SimpleUploadedFile(nombre, imagen_bytes() if contenido is None else contenido, content_type=content_type)


class ComprobanteBase(PedidoBase):
    """Pedido por transferencia de $5.00 (más IVA) y un MEDIA_ROOT temporal con FileSystemStorage."""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp(prefix='comprobantes_t4_')
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajustes = override_settings(
            STORAGES={**settings.STORAGES, 'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}},
            MEDIA_ROOT=self.media,
        )
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        CuentaBancaria.objects.create(
            empresa=self.empresa, banco='Banco Pichincha', tipo='ahorros', numero='2200123456', titular='Panadería SA',
        )
        self.venta = self.crear_pedido()

    def crear_pedido(self, **extra):
        respuesta = self.enviar(self.datos(**extra))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        return Venta.objects.latest('id')

    def url_subida(self, venta=None, slug=None):
        venta = venta or self.venta
        return reverse('comprobante_subir', args=[slug or self.empresa.slug, venta.token])

    def url_pagina(self, venta=None):
        venta = venta or self.venta
        return reverse('pedido_publico', args=[venta.empresa.slug, venta.token])

    def subir(self, imagen=None, monto='11.50', venta=None, cliente=None, **extra):
        datos = {'monto_declarado': monto, 'imagen': archivo() if imagen is None else imagen}
        extra.setdefault('REMOTE_ADDR', IP)
        return (cliente or self.client).post(self.url_subida(venta), datos, **extra)

    def archivos_guardados(self):
        return [os.path.join(raiz, nombre) for raiz, _, nombres in os.walk(self.media) for nombre in nombres]

    def assertNadaGuardado(self, respuesta=None, mensaje=None, status=400):
        if respuesta is not None:
            self.assertEqual(respuesta.status_code, status, respuesta.content[:300])
        if mensaje is not None:
            self.assertContains(respuesta, mensaje, status_code=status)
        self.assertEqual(ComprobantePago.objects.count(), 0)
        self.assertEqual(self.archivos_guardados(), [])
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.estado, 'pendiente_pago')


class SubidaValidaTests(ComprobanteBase):
    """S5 y S8: el cliente sube su comprobante y el pedido sigue en `pendiente_pago`."""

    def test_png_valido_crea_un_comprobante_pendiente_y_el_pedido_sigue_pendiente_de_pago(self):
        respuesta = self.subir(monto='11.50')
        self.assertRedirects(respuesta, self.url_pagina(), fetch_redirect_response=False)
        comprobante = ComprobantePago.objects.get()
        self.assertEqual(comprobante.venta, self.venta)
        self.assertEqual(comprobante.estado, 'pendiente')
        self.assertEqual(comprobante.monto_declarado, Decimal('11.50'))
        self.assertIsNone(comprobante.revisado_por)
        self.assertIsNone(comprobante.revisado_en)
        self.assertIsNotNone(comprobante.creado_en)
        self.assertEqual(len(self.archivos_guardados()), 1)
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.estado, 'pendiente_pago')

    def test_jpeg_valido_se_acepta(self):
        respuesta = self.subir(archivo('foto.jpg', imagen_bytes('JPEG'), 'image/jpeg'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(ComprobantePago.objects.get().imagen.name.endswith('.jpg'))

    def test_la_pagina_muestra_que_el_comprobante_esta_en_revision(self):
        self.subir()
        respuesta = self.client.get(self.url_pagina())
        self.assertContains(respuesta, 'Comprobante recibido, en revisión')
        self.assertContains(respuesta, 'Recibido')  # Tienda T4b: nombre para el cliente

    def test_una_imagen_real_se_acepta_aunque_el_nombre_y_el_tipo_declarado_mientan(self):
        # La verificación es con Pillow, no por extensión ni por content-type.
        respuesta = self.subir(archivo('nota.txt', imagen_bytes('PNG'), 'text/plain'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(ComprobantePago.objects.get().imagen.name.endswith('.png'))

    def test_el_limite_de_5_mb_es_inclusivo(self):
        base = imagen_bytes()
        justo = base + b'\0' * (5 * MB - len(base))   # PNG válido con bytes extra al final: pesa exactamente 5 MB
        self.assertEqual(len(justo), 5 * MB)
        self.assertEqual(self.subir(archivo(contenido=justo)).status_code, 302)
        self.assertEqual(ComprobantePago.objects.count(), 1)


class ArchivoInvalidoTests(ComprobanteBase):
    """S6: solo imágenes reales verificadas con Pillow, máximo 5 MB; si se rechaza no se guarda nada."""

    def test_un_html_renombrado_a_jpg_se_rechaza_y_no_se_guarda_nada(self):
        html = b'<html><script>alert(1)</script></html>'
        respuesta = self.subir(archivo('comprobante.jpg', html, 'image/jpeg'))
        self.assertNadaGuardado(respuesta, MENSAJE_FORMATO)

    def test_una_imagen_truncada_o_corrupta_se_rechaza(self):
        respuesta = self.subir(archivo('roto.png', imagen_bytes()[:30], 'image/png'))
        self.assertNadaGuardado(respuesta, MENSAJE_FORMATO)

    def test_un_formato_de_imagen_no_permitido_se_rechaza(self):
        respuesta = self.subir(archivo('animado.gif', imagen_bytes('GIF'), 'image/gif'))
        self.assertNadaGuardado(respuesta, MENSAJE_FORMATO)

    def test_un_archivo_vacio_se_rechaza(self):
        respuesta = self.subir(archivo('vacio.png', b'', 'image/png'))
        self.assertNadaGuardado(respuesta)

    def test_sin_archivo_se_rechaza(self):
        respuesta = self.client.post(self.url_subida(), {'monto_declarado': '11.50'}, REMOTE_ADDR=IP)
        self.assertNadaGuardado(respuesta, 'Sube la foto de tu comprobante.')

    def test_mas_de_5_mb_se_rechaza_y_no_se_guarda_nada(self):
        base = imagen_bytes()
        pesado = base + b'\0' * (5 * MB + 1 - len(base))
        respuesta = self.subir(archivo(contenido=pesado))
        self.assertNadaGuardado(respuesta, MENSAJE_TAMANO)

    def test_un_envio_enorme_se_rechaza_con_el_mismo_mensaje(self):
        pesado = imagen_bytes() + b'\0' * (8 * MB)
        respuesta = self.subir(archivo(contenido=pesado))
        self.assertNadaGuardado(respuesta, MENSAJE_TAMANO)


class NombreAleatorioTests(ComprobanteBase):
    """S6: el archivo se guarda con nombre aleatorio, nunca con el que manda el cliente."""

    def test_el_nombre_guardado_es_aleatorio_y_no_es_el_que_subio_el_cliente(self):
        self.subir(archivo('mi-transferencia-secreta.png'))
        nombre = ComprobantePago.objects.get().imagen.name
        self.assertRegex(nombre, NOMBRE_ALEATORIO)
        self.assertNotIn('transferencia', nombre)
        self.assertNotIn('secreta', os.path.basename(self.archivos_guardados()[0]))

    def test_la_misma_imagen_subida_dos_veces_recibe_nombres_distintos(self):
        self.subir(archivo('igual.png'))
        self.subir(archivo('igual.png'))
        nombres = list(ComprobantePago.objects.values_list('imagen', flat=True))
        self.assertEqual(len(set(nombres)), 2)

    def test_un_nombre_con_ruta_o_extension_peligrosa_no_llega_al_disco(self):
        self.subir(archivo('../../etc/pasar.html.png'))
        nombre = ComprobantePago.objects.get().imagen.name
        self.assertRegex(nombre, NOMBRE_ALEATORIO)
        for ruta in self.archivos_guardados():
            self.assertTrue(os.path.abspath(ruta).startswith(os.path.abspath(self.media)))

    def test_la_extension_sale_del_formato_verificado_y_no_del_nombre_del_cliente(self):
        self.subir(archivo('foto.png', imagen_bytes('JPEG'), 'image/png'))
        self.assertTrue(ComprobantePago.objects.get().imagen.name.endswith('.jpg'))


class MontoDeclaradoTests(ComprobanteBase):

    def test_montos_invalidos_se_rechazan_y_no_guardan_nada(self):
        for monto in ['-5', '0', '0.00', 'abc', '', '12,3,4', '99999999999', '1e3x']:
            with self.subTest(monto=monto):
                respuesta = self.subir(monto=monto)
                self.assertNadaGuardado(respuesta, status=400)
                self.assertContains(respuesta, 'monto', status_code=400, msg_prefix=f'monto={monto!r}')

    def test_el_mensaje_de_un_monto_negativo_esta_en_espanol(self):
        respuesta = self.subir(monto='-5')
        self.assertContains(respuesta, MENSAJE_MONTO, status_code=400)

    def test_un_monto_con_mas_de_dos_decimales_se_rechaza(self):
        respuesta = self.subir(monto='11.505')
        self.assertNadaGuardado(respuesta, status=400)

    def test_el_monto_declarado_puede_diferir_del_total_del_pedido(self):
        # El cliente declara lo que transfirió; el dueño lo compara con el total al revisar (T5).
        self.subir(monto='5.00')
        self.assertEqual(ComprobantePago.objects.get().monto_declarado, Decimal('5.00'))


class EstadoDelPedidoTests(ComprobanteBase):
    """Solo los pedidos por transferencia en `pendiente_pago` aceptan comprobante."""

    def test_un_pedido_en_efectivo_no_muestra_formulario_y_su_post_se_rechaza(self):
        efectivo = self.crear_pedido(metodo_pago='efectivo')
        pagina = self.client.get(self.url_pagina(efectivo))
        self.assertContains(pagina, 'Pagas al retirar')
        self.assertNotContains(pagina, 'enctype="multipart/form-data"')
        self.assertNotContains(pagina, 'name="imagen"')
        respuesta = self.subir(venta=efectivo)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(ComprobantePago.objects.count(), 0)
        self.assertEqual(self.archivos_guardados(), [])

    def test_un_pedido_que_ya_no_esta_pendiente_de_pago_no_acepta_comprobantes(self):
        for estado in ['pagado', 'en_preparacion', 'listo', 'en_camino', 'completada', 'anulada']:
            with self.subTest(estado=estado):
                Venta.objects.filter(pk=self.venta.pk).update(estado=estado)
                pagina = self.client.get(self.url_pagina())
                self.assertNotContains(pagina, 'name="imagen"')
                respuesta = self.subir()
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(ComprobantePago.objects.count(), 0)
                self.assertEqual(self.archivos_guardados(), [])
                self.venta.refresh_from_db()
                self.assertEqual(self.venta.estado, estado)

    def test_la_pagina_de_un_pedido_pendiente_muestra_el_formulario(self):
        pagina = self.client.get(self.url_pagina())
        self.assertContains(pagina, 'enctype="multipart/form-data"')
        self.assertContains(pagina, 'name="imagen"')
        self.assertContains(pagina, 'name="monto_declarado"')
        self.assertContains(pagina, 'name="csrfmiddlewaretoken"')
        self.assertContains(pagina, self.url_subida())

    def test_un_pedido_pagado_muestra_el_estado_del_ultimo_comprobante_en_vez_del_formulario(self):
        self.subir()
        ComprobantePago.objects.update(estado='aprobado')
        Venta.objects.filter(pk=self.venta.pk).update(estado='pagado')
        pagina = self.client.get(self.url_pagina())
        self.assertNotContains(pagina, 'name="imagen"')
        self.assertContains(pagina, 'Comprobante aprobado')

    def test_get_a_la_ruta_de_subida_no_esta_permitido(self):
        self.assertEqual(self.client.get(self.url_subida()).status_code, 405)


class ReintentoTests(ComprobanteBase):
    """S7: tras un rechazo el cliente puede subir otro; mientras uno está en revisión puede reemplazarlo."""

    def test_despues_de_un_rechazo_se_puede_subir_otro_comprobante(self):
        self.subir()
        ComprobantePago.objects.update(estado='rechazado')
        pagina = self.client.get(self.url_pagina())
        self.assertContains(pagina, 'Comprobante rechazado')
        self.assertContains(pagina, 'name="imagen"')
        self.assertEqual(self.subir().status_code, 302)
        self.assertEqual(ComprobantePago.objects.count(), 2)
        self.assertEqual(ComprobantePago.objects.filter(estado='pendiente').count(), 1)
        self.assertContains(self.client.get(self.url_pagina()), 'Comprobante recibido, en revisión')

    def test_mientras_hay_uno_en_revision_se_puede_subir_otro_que_pasa_a_ser_el_ultimo(self):
        from ventas.pedidos import ultimo_comprobante
        self.subir(monto='5.00')
        self.subir(monto='11.50')
        self.assertEqual(ComprobantePago.objects.count(), 2)
        self.assertEqual(ultimo_comprobante(self.venta).monto_declarado, Decimal('11.50'))

    def test_hay_un_tope_de_comprobantes_en_revision_por_pedido(self):
        for _ in range(5):
            self.assertEqual(self.subir().status_code, 302)
        respuesta = self.subir()
        self.assertContains(respuesta, 'Ya subiste varios comprobantes', status_code=400)
        self.assertEqual(ComprobantePago.objects.count(), 5)
        self.assertEqual(len(self.archivos_guardados()), 5)


class RutaPublicaTests(ComprobanteBase):
    """S9: se llega al comprobante solo por el token de su pedido."""

    def assert404SinGuardar(self, respuesta):
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(ComprobantePago.objects.count(), 0)
        self.assertEqual(self.archivos_guardados(), [])

    def test_slug_de_otra_empresa_da_404(self):
        otra, _ = crear_empresa_con_dueno('rival')
        self.assert404SinGuardar(self.client.post(
            self.url_subida(slug=otra.slug), {'monto_declarado': '5', 'imagen': archivo()}, REMOTE_ADDR=IP))

    def test_token_inexistente_da_404(self):
        url = reverse('comprobante_subir', args=[self.empresa.slug, uuid.uuid4()])
        self.assert404SinGuardar(self.client.post(url, {'monto_declarado': '5', 'imagen': archivo()}, REMOTE_ADDR=IP))

    def test_el_id_numerico_del_pedido_no_sirve(self):
        url = f'/tienda/{self.empresa.slug}/pedido/{self.venta.id}/comprobante/'
        self.assert404SinGuardar(self.client.post(url, {'monto_declarado': '5', 'imagen': archivo()}, REMOTE_ADDR=IP))

    def test_una_venta_que_no_es_de_la_tienda_da_404_aunque_se_conozca_su_token(self):
        Venta.objects.filter(pk=self.venta.pk).update(canal='mostrador')
        self.assert404SinGuardar(self.subir())

    def test_no_existe_ruta_para_listar_ni_abrir_comprobantes_por_id(self):
        self.subir()
        comprobante = ComprobantePago.objects.get()
        for ruta in [
            f'/tienda/{self.empresa.slug}/pedido/{self.venta.token}/comprobante/{comprobante.id}/',
            f'/tienda/{self.empresa.slug}/comprobantes/',
            f'/tienda/{self.empresa.slug}/comprobante/{comprobante.id}/',
            f'/comprobantes/{comprobante.id}/',
        ]:
            with self.subTest(ruta=ruta):
                self.assertEqual(self.client.get(ruta).status_code, 404)

    def test_la_pagina_de_un_pedido_nunca_muestra_el_comprobante_de_otro(self):
        otro = self.crear_pedido()
        self.subir(venta=otro)
        pagina = self.client.get(self.url_pagina(self.venta))
        self.assertNotContains(pagina, 'Comprobante recibido')
        self.assertNotContains(pagina, 'comprobantes/')
        self.assertContains(pagina, 'name="imagen"')

    def test_la_pagina_muestra_el_estado_pero_nunca_la_ruta_de_la_imagen(self):
        self.subir()
        nombre = os.path.basename(ComprobantePago.objects.get().imagen.name)
        self.assertNotContains(self.client.get(self.url_pagina()), nombre)

    def test_cada_comprobante_queda_ligado_al_pedido_del_token(self):
        otro = self.crear_pedido()
        self.subir(venta=otro)
        self.assertEqual(ComprobantePago.objects.get().venta, otro)


class SuspensionLimiteYCsrfTests(ComprobanteBase):

    def test_una_empresa_suspendida_no_recibe_comprobantes(self):
        self.empresa.activa = False
        self.empresa.save()
        respuesta = self.subir()
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(ComprobantePago.objects.count(), 0)
        self.assertEqual(self.archivos_guardados(), [])

    def test_una_empresa_sin_suscripcion_vigente_no_recibe_comprobantes(self):
        self.empresa.suscripcion.delete()
        respuesta = self.client.post(
            self.url_subida(), {'monto_declarado': '5', 'imagen': archivo()}, REMOTE_ADDR=IP)
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(ComprobantePago.objects.count(), 0)

    def test_un_plan_sin_el_modulo_tienda_no_recibe_comprobantes(self):
        self.empresa.suscripcion.plan.modulos.remove(*self.empresa.suscripcion.plan.modulos.filter(codigo='tienda'))
        respuesta = self.subir()
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(ComprobantePago.objects.count(), 0)
        self.assertEqual(self.archivos_guardados(), [])
        self.assertNotContains(self.client.get(self.url_pagina()), 'name="imagen"')

    def test_la_pagina_de_una_empresa_suspendida_no_ofrece_el_formulario(self):
        self.empresa.activa = False
        self.empresa.save()
        pagina = self.client.get(self.url_pagina())
        self.assertNotContains(pagina, 'name="imagen"')

    def test_la_subida_once_desde_la_misma_ip_recibe_429(self):
        for numero in range(1, 11):
            respuesta = self.client.post(self.url_subida(), {}, REMOTE_ADDR=IP)
            self.assertNotEqual(respuesta.status_code, 429, f'El intento {numero} no debe limitarse')
        respuesta = self.subir()
        self.assertEqual(respuesta.status_code, 429)
        self.assertEqual(ComprobantePago.objects.count(), 0)

    def test_otra_ip_no_comparte_el_contador(self):
        for _ in range(10):
            self.client.post(self.url_subida(), {}, REMOTE_ADDR=IP)
        self.assertEqual(self.subir(REMOTE_ADDR='203.0.113.99').status_code, 302)

    def test_el_limite_de_subidas_es_independiente_del_de_crear_pedidos(self):
        # La clase base ya creó un pedido con esta IP; 10 subidas más no agotan el contador de pedidos.
        for _ in range(10):
            self.client.post(self.url_subida(), {}, REMOTE_ADDR=IP)
        self.assertEqual(self.enviar().status_code, 201)

    def test_exige_token_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        respuesta = self.subir(cliente=cliente)
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(ComprobantePago.objects.count(), 0)
        self.assertEqual(self.archivos_guardados(), [])

    def test_con_token_csrf_valido_la_subida_funciona(self):
        cliente = Client(enforce_csrf_checks=True)
        pagina = cliente.get(self.url_pagina())
        token = pagina.cookies['csrftoken'].value
        respuesta = cliente.post(self.url_subida(), {
            'monto_declarado': '11.50', 'imagen': archivo(), 'csrfmiddlewaretoken': token,
        }, REMOTE_ADDR=IP)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(ComprobantePago.objects.count(), 1)


class PaginaDelPedidoSigueFuncionandoTests(ComprobanteBase):
    """PRESERVE (T3): la página del pedido sigue igual para transferencia y efectivo."""

    def test_transferencia_sigue_mostrando_estado_detalle_total_y_cuentas(self):
        pagina = self.client.get(self.url_pagina())
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, 'Recibido')  # Tienda T4b
        self.assertContains(pagina, 'Pan de yuca')
        self.assertContains(pagina, '$5.75')
        self.assertContains(pagina, 'Banco Pichincha')
        self.assertNotContains(pagina, 'Comprobante recibido')
        self.assertIn('no-store', pagina['Cache-Control'])

    def test_efectivo_sigue_mostrando_pagas_al_retirar_sin_cuentas(self):
        efectivo = self.crear_pedido(metodo_pago='efectivo')
        pagina = self.client.get(self.url_pagina(efectivo))
        self.assertContains(pagina, 'Pagas al retirar')
        self.assertNotContains(pagina, 'Banco Pichincha')

    def test_el_modelo_tiene_los_campos_de_s5(self):
        campos = {campo.name for campo in ComprobantePago._meta.get_fields()}
        self.assertTrue({'venta', 'imagen', 'monto_declarado', 'estado', 'revisado_por', 'revisado_en'} <= campos)
        self.assertEqual(
            [valor for valor, _ in ComprobantePago.ESTADO_CHOICES], ['pendiente', 'aprobado', 'rechazado'])


class ImagenCorruptaTests(ComprobanteBase):
    """S6 (corrección D1): una imagen cortada o corrupta no es una imagen real, aunque la cabecera sea válida."""

    def assertRechazada(self, contenido, nombre='foto.jpg', tipo='image/jpeg'):
        respuesta = self.subir(archivo(nombre, contenido, tipo))
        self.assertNadaGuardado(respuesta, MENSAJE_FORMATO)

    def test_un_jpeg_cortado_al_60_por_ciento_se_rechaza(self):
        datos = imagen_ruidosa_bytes('JPEG')
        self.assertRechazada(datos[: int(len(datos) * 0.6)])

    def test_un_jpeg_sin_marcador_de_fin_se_rechaza(self):
        datos = imagen_ruidosa_bytes('JPEG')
        self.assertEqual(datos[-2:], b'\xff\xd9')
        self.assertRechazada(datos[:-2])

    def test_una_cabecera_jpeg_seguida_de_ceros_se_rechaza(self):
        datos = imagen_ruidosa_bytes('JPEG')
        self.assertRechazada(datos[:100] + b'\0' * 50)

    def test_un_png_cortado_se_rechaza(self):
        datos = imagen_ruidosa_bytes('PNG')
        self.assertRechazada(datos[: int(len(datos) * 0.6)], 'foto.png', 'image/png')

    def test_un_webp_cortado_se_rechaza(self):
        datos = imagen_ruidosa_bytes('WEBP')
        self.assertRechazada(datos[: int(len(datos) * 0.6)], 'foto.webp', 'image/webp')

    def test_un_jpeg_con_miniatura_exif_pero_cortado_se_rechaza(self):
        # La miniatura incrustada trae su propio marcador de fin: no debe hacer pasar al JPEG principal.
        miniatura = BytesIO()
        Image.new('RGB', (8, 8), (5, 5, 5)).save(miniatura, format='JPEG')
        principal = imagen_ruidosa_bytes('JPEG')
        segmento = b'Exif\0\0' + miniatura.getvalue()
        app1 = b'\xff\xe1' + (len(segmento) + 2).to_bytes(2, 'big') + segmento
        datos = principal[:2] + app1 + principal[2:]
        with Image.open(BytesIO(datos)) as imagen:   # la prueba parte de un JPEG válido con esa miniatura
            imagen.load()
        self.assertRechazada(datos[: int(len(datos) * 0.6)])
        self.assertEqual(self.subir(archivo('ok.jpg', datos, 'image/jpeg')).status_code, 302)


class ContenidoLimpioTests(ComprobanteBase):
    """S6 (corrección D3): se guarda una copia re-codificada por Pillow, sin bytes ni metadatos ajenos."""

    SCRIPT = b'<script>alert(document.cookie)</script>'

    def guardado(self):
        archivos = self.archivos_guardados()
        self.assertEqual(len(archivos), 1)
        with open(archivos[0], 'rb') as f:
            return f.read()

    def assertImagenLimpia(self, formato_esperado):
        contenido = self.guardado()
        self.assertNotIn(b'<script', contenido)
        with Image.open(BytesIO(contenido)) as imagen:
            imagen.load()
            self.assertEqual(imagen.format, formato_esperado)

    def test_html_agregado_despues_de_un_png_no_se_guarda(self):
        respuesta = self.subir(archivo('a.png', imagen_bytes('PNG') + self.SCRIPT))
        self.assertEqual(respuesta.status_code, 302)
        self.assertImagenLimpia('PNG')

    def test_html_agregado_despues_de_un_jpeg_no_se_guarda(self):
        respuesta = self.subir(archivo('a.jpg', imagen_bytes('JPEG') + self.SCRIPT, 'image/jpeg'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertImagenLimpia('JPEG')

    def test_html_agregado_despues_de_un_webp_no_se_guarda(self):
        respuesta = self.subir(archivo('a.webp', imagen_bytes('WEBP') + self.SCRIPT, 'image/webp'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertImagenLimpia('WEBP')

    def test_un_trozo_de_texto_con_script_dentro_de_un_png_no_se_guarda(self):
        info = PngImagePlugin.PngInfo()
        info.add_text('Comentario', '<script>alert(1)</script>')
        buffer = BytesIO()
        Image.new('RGB', (40, 30), (1, 2, 3)).save(buffer, format='PNG', pnginfo=info)
        self.assertIn(b'<script', buffer.getvalue())   # la prueba parte de un archivo realmente contaminado
        respuesta = self.subir(archivo('a.png', buffer.getvalue()))
        self.assertEqual(respuesta.status_code, 302)
        self.assertImagenLimpia('PNG')

    def test_los_metadatos_exif_de_un_jpeg_no_se_guardan(self):
        exif = Image.Exif()
        exif[0x010E] = '<script>alert(1)</script>'   # ImageDescription
        buffer = BytesIO()
        Image.new('RGB', (40, 30), (1, 2, 3)).save(buffer, format='JPEG', exif=exif)
        self.assertIn(b'<script', buffer.getvalue())
        self.assertEqual(self.subir(archivo('a.jpg', buffer.getvalue(), 'image/jpeg')).status_code, 302)
        self.assertImagenLimpia('JPEG')

    def test_la_copia_conserva_el_tamano_de_la_imagen(self):
        buffer = BytesIO()
        Image.new('RGB', (64, 48), (9, 9, 9)).save(buffer, format='PNG')
        self.subir(archivo('a.png', buffer.getvalue()))
        with Image.open(self.archivos_guardados()[0]) as imagen:
            self.assertEqual(imagen.size, (64, 48))

    def test_un_png_con_paleta_y_transparencia_se_guarda_como_png(self):
        buffer = BytesIO()
        Image.new('P', (20, 20), 0).save(buffer, format='PNG', transparency=0)
        self.assertEqual(self.subir(archivo('p.png', buffer.getvalue())).status_code, 302)
        self.assertImagenLimpia('PNG')

    def test_un_png_con_transparencia_se_guarda_como_png(self):
        buffer = BytesIO()
        Image.new('RGBA', (20, 20), (1, 2, 3, 100)).save(buffer, format='PNG')
        self.assertEqual(self.subir(archivo('t.png', buffer.getvalue())).status_code, 302)
        self.assertImagenLimpia('PNG')

    def test_un_jpeg_y_un_png_normales_siguen_subiendo(self):
        self.assertEqual(self.subir(archivo('a.jpg', imagen_bytes('JPEG'), 'image/jpeg')).status_code, 302)
        self.assertEqual(self.subir(archivo('a.png', imagen_bytes('PNG'))).status_code, 302)
        self.assertEqual(
            sorted(os.path.splitext(n)[1] for n in ComprobantePago.objects.values_list('imagen', flat=True)),
            ['.jpg', '.png'],
        )


class ImagenMpoTests(ComprobanteBase):
    """S6 (corrección D2): un JPEG de varias imágenes (MPO) de un teléfono es una foto válida."""

    def test_un_mpo_se_acepta_y_se_guarda_como_jpeg(self):
        datos = imagen_mpo_bytes()
        with Image.open(BytesIO(datos)) as imagen:
            self.assertEqual(imagen.format, 'MPO')   # la prueba parte de un MPO real
        respuesta = self.subir(archivo('IMG_001.jpg', datos, 'image/jpeg'))
        self.assertEqual(respuesta.status_code, 302)
        comprobante = ComprobantePago.objects.get()
        self.assertRegex(comprobante.imagen.name, NOMBRE_ALEATORIO)
        self.assertTrue(comprobante.imagen.name.endswith('.jpg'))
        with Image.open(self.archivos_guardados()[0]) as imagen:
            imagen.load()
            self.assertEqual(imagen.format, 'JPEG')


class LimiteDePixelesTests(ComprobanteBase):
    """S6 (corrección D5): tope de 25 megapíxeles para no agotar la memoria al decodificar."""

    def png_de(self, ancho, alto):
        buffer = BytesIO()
        Image.new('1', (ancho, alto)).save(buffer, format='PNG')   # modo 1: pesa poco aunque tenga millones de píxeles
        return buffer.getvalue()

    def test_una_imagen_de_mas_de_25_megapixeles_se_rechaza(self):
        datos = self.png_de(5100, 5100)
        self.assertLess(len(datos), 5 * MB)
        respuesta = self.subir(archivo('enorme.png', datos))
        self.assertNadaGuardado(respuesta, MENSAJE_PIXELES)

    def test_una_imagen_de_exactamente_25_megapixeles_se_acepta(self):
        respuesta = self.subir(archivo('justa.png', self.png_de(5000, 5000)))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(ComprobantePago.objects.count(), 1)


class RegistroSinBloqueoLargoTests(ComprobanteBase):
    """D6: el archivo se sube al almacenamiento antes de bloquear el pedido; si el bloqueo revela un rechazo, se limpia."""

    def test_si_el_pedido_cambia_despues_de_subir_el_archivo_no_queda_nada_guardado(self):
        from ventas import pedidos
        real = pedidos._revisar_pedido
        llamadas = []

        def cambia_en_la_segunda(venta):
            llamadas.append(venta.pk)
            if len(llamadas) == 2:   # la revisión hecha con el pedido bloqueado
                raise pedidos.ComprobanteRechazado('Este pedido ya no acepta comprobantes.')
            return real(venta)

        with mock.patch.object(pedidos, '_revisar_pedido', side_effect=cambia_en_la_segunda):
            respuesta = self.subir()
        self.assertEqual(len(llamadas), 2)
        self.assertNadaGuardado(respuesta, 'Este pedido ya no acepta comprobantes.')
