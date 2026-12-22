"""Pulido T3 (S4): «Nuevo producto» abre un modal dentro de Productos; la misma vista sirve la página completa."""
import json
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from productos.tests import ALMACEN_EN_MEMORIA, imagen_png
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}
DATOS = {'nombre': 'Camisa de lino', 'precio': '12.50', 'stock': '4', 'estado': 'disponible'}


class ModalCrearProductoTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('modal-prod-a')
        self.otra, _ = crear_empresa_con_dueno('modal-prod-b')
        self.client.force_login(self.dueno)
        self.url = reverse('crear_producto')

    def post_ajax(self, datos=None, **extra):
        return self.client.post(self.url, datos if datos is not None else DATOS, **AJAX, **extra)

    # --- GET: el formulario como fragmento ---
    def test_get_ajax_devuelve_solo_el_formulario(self):
        respuesta = self.client.get(self.url, **AJAX)
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        for campo in ('nombre', 'precio', 'stock', 'imagen', 'estado'):
            self.assertIn(f'name="{campo}"', html)
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertNotIn('<html', html)
        self.assertNotIn('ds-shell', html)

    def test_get_con_modal_1_tambien_devuelve_el_fragmento(self):
        html = self.client.get(self.url, {'modal': '1'}).content.decode()
        self.assertIn('name="nombre"', html)
        self.assertNotIn('<html', html)

    def test_el_fragmento_ofrece_solo_tipos_de_la_empresa(self):
        from productos.models import TipoProducto
        TipoProducto.objects.create(empresa=self.empresa, nombre='Ropa propia')
        TipoProducto.objects.create(empresa=self.otra, nombre='Tipo ajeno')
        html = self.client.get(self.url, **AJAX).content.decode()
        self.assertIn('Ropa propia', html)
        self.assertNotIn('Tipo ajeno', html)

    # --- POST válido ---
    def test_post_ajax_valido_crea_el_producto_de_la_empresa_y_responde_json(self):
        respuesta = self.post_ajax()
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        producto = Producto.objects.get(nombre='Camisa de lino')
        self.assertEqual(producto.empresa, self.empresa)
        self.assertEqual(producto.precio, Decimal('12.50'))
        self.assertEqual(datos, {'ok': True, 'id': producto.pk, 'mensaje': '¡Producto creado exitosamente!'})
        self.assertFalse(Producto.objects.filter(empresa=self.otra).exists())

    def test_post_ajax_valido_deja_el_aviso_para_el_toast_tras_recargar(self):
        self.post_ajax()
        html = self.client.get(reverse('lista_productos')).content.decode()
        self.assertIn('¡Producto creado exitosamente!', html)

    @override_settings(STORAGES=ALMACEN_EN_MEMORIA)
    def test_post_ajax_guarda_la_imagen_subida(self):
        archivo = SimpleUploadedFile('foto.png', imagen_png(), content_type='image/png')
        respuesta = self.post_ajax({**DATOS, 'imagen': archivo})
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(Producto.objects.get(pk=respuesta.json()['id']).imagen.name.endswith('.png'))

    # --- POST inválido ---
    def test_post_ajax_invalido_responde_400_con_errores_en_espanol_y_no_crea(self):
        respuesta = self.post_ajax({'nombre': '', 'precio': '', 'stock': '', 'estado': 'disponible'})
        self.assertEqual(respuesta.status_code, 400)
        datos = respuesta.json()
        self.assertFalse(datos['ok'])
        self.assertEqual(datos['errores']['nombre'], ['El nombre del producto es obligatorio.'])
        self.assertEqual(datos['errores']['precio'], ['El precio de venta es obligatorio.'])
        self.assertEqual(datos['errores']['stock'], ['Debes indicar el stock.'])
        self.assertFalse(Producto.objects.exists())

    def test_post_ajax_invalido_no_deja_avisos_pendientes(self):
        self.post_ajax({'nombre': '', 'precio': '', 'stock': '', 'estado': 'disponible'})
        html = self.client.get(reverse('lista_productos')).content.decode()
        self.assertNotIn('es obligatorio', html)

    @override_settings(STORAGES=ALMACEN_EN_MEMORIA)
    def test_post_ajax_con_imagen_invalida_responde_400_en_el_campo_imagen(self):
        archivo = SimpleUploadedFile('foto.png', b'no soy una imagen', content_type='image/png')
        respuesta = self.post_ajax({**DATOS, 'imagen': archivo})
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('imagen', respuesta.json()['errores'])
        self.assertFalse(Producto.objects.exists())

    # --- permisos ---
    def empleado(self, permisos):
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Cargo', permisos_detallados={'productos': permisos})
        cargo.modulos_permitidos.add(ModuloSaaS.objects.get(codigo='productos'))
        usuario = User.objects.create_user('emp-modal-prod', password='Clave-prueba-123')
        UserProfile.objects.update_or_create(
            user=usuario, defaults={'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo})
        self.client.force_login(usuario)

    def test_empleado_sin_crear_queda_bloqueado_en_get_y_post(self):
        self.empleado(['ver'])
        self.assertEqual(self.client.get(self.url, **AJAX).status_code, 403)
        self.assertEqual(self.post_ajax().status_code, 403)
        self.assertFalse(Producto.objects.exists())

    def test_empleado_con_crear_puede_usar_el_modal(self):
        self.empleado(['ver', 'crear'])
        self.assertEqual(self.post_ajax().status_code, 200)
        self.assertEqual(Producto.objects.get().empresa, self.empresa)

    # --- la página completa sigue igual ---
    def test_pagina_completa_get_sigue_mostrando_el_formulario_con_el_menu(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Crear Nuevo Producto')
        self.assertContains(respuesta, 'ds-shell')
        self.assertContains(respuesta, 'name="nombre"')
        self.assertContains(respuesta, 'id="btnGuardarProducto"')

    def test_pagina_completa_post_valido_crea_y_redirige(self):
        respuesta = self.client.post(self.url, DATOS)
        self.assertRedirects(respuesta, reverse('lista_productos'))
        self.assertEqual(Producto.objects.get().empresa, self.empresa)

    def test_pagina_completa_post_invalido_vuelve_a_mostrar_el_formulario(self):
        respuesta = self.client.post(self.url, {'nombre': '', 'precio': '', 'stock': '', 'estado': 'disponible'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'El nombre del producto es obligatorio.')
        self.assertFalse(Producto.objects.exists())

    # --- la lista trae el modal y el gancho ?nuevo=1 ---
    def test_la_lista_trae_el_modal_y_el_boton_que_lo_abre(self):
        html = self.client.get(reverse('lista_productos')).content.decode()
        self.assertIn('id="modalCrearRecurso"', html)
        self.assertIn(f'data-url-formulario="{self.url}"', html)
        self.assertIn(f'href="{self.url}" class="btn btn-primary prod-cta" data-modal-crear', html)

    def test_el_menu_lateral_apunta_a_la_lista_con_nuevo_1_y_conserva_el_href(self):
        html = self.client.get(reverse('lista_clientes')).content.decode()
        self.assertIn(f'href="{self.url}"', html)
        self.assertIn(f'data-modal-crear="producto" data-nuevo-url="{reverse("lista_productos")}?nuevo=1"', html)
        self.assertIn('js/modal_crear.js', html)

    def test_el_script_abre_el_modal_con_nuevo_1_y_lee_la_respuesta_con_leerRespuestaJSON(self):
        js = (Path(settings.BASE_DIR) / 'static' / 'js' / 'modal_crear.js').read_text(encoding='utf-8')
        self.assertIn("'nuevo'", js)
        self.assertIn('leerRespuestaJSON', js)
        self.assertIn('X-CSRFToken', js)
        self.assertIn('FormData', js)
