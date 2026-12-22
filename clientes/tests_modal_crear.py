"""Pulido T3 (S4): «Nuevo cliente» abre un modal dentro de Clientes; la misma vista sirve la página completa."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

from .models import Cliente, CuentaCliente

AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}
DATOS = {'nombre': 'Carla Ruiz', 'tipo_identificacion': 'cedula', 'ruc_cedula': '1714616123',
         'telefono': '0998887777', 'email': '', 'direccion': '', 'notas': ''}


class ModalCrearClienteTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('modal-cli-a')
        self.otra, _ = crear_empresa_con_dueno('modal-cli-b')
        self.client.force_login(self.dueno)
        self.url = reverse('crear_cliente')

    def post_ajax(self, datos=None):
        return self.client.post(self.url, datos if datos is not None else DATOS, **AJAX)

    # --- GET ---
    def test_get_ajax_devuelve_solo_el_formulario(self):
        respuesta = self.client.get(self.url, **AJAX)
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        for campo in ('nombre', 'tipo_identificacion', 'ruc_cedula', 'email', 'telefono', 'direccion', 'notas'):
            self.assertIn(f'name="{campo}"', html)
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertNotIn('<html', html)
        self.assertNotIn('ds-shell', html)

    def test_get_con_modal_1_tambien_devuelve_el_fragmento(self):
        self.assertNotIn('<html', self.client.get(self.url, {'modal': '1'}).content.decode())

    # --- POST válido ---
    def test_post_ajax_valido_crea_el_cliente_solo_para_la_empresa_y_responde_json(self):
        respuesta = self.post_ajax()
        self.assertEqual(respuesta.status_code, 200)
        cliente = Cliente.objects.get(ruc_cedula='1714616123')
        self.assertEqual(respuesta.json(), {'ok': True, 'id': cliente.pk,
                                            'mensaje': 'Cliente "Carla Ruiz" creado exitosamente.'})
        self.assertEqual(list(cliente.empresas.all()), [self.empresa])

    def test_post_ajax_valido_con_tienda_en_el_plan_crea_su_cuenta_de_la_tienda(self):
        self.post_ajax()
        cuenta = CuentaCliente.objects.get(empresa=self.empresa, cedula='1714616123')
        self.assertTrue(cuenta.codigo_activacion)
        self.assertFalse(CuentaCliente.objects.filter(empresa=self.otra).exists())

    def test_post_ajax_valido_sin_tienda_en_el_plan_no_crea_cuenta(self):
        empresa, dueno = crear_empresa_con_dueno('modal-cli-sin', plan=plan_con_modulos('clientes', 'ventas'))
        self.client.force_login(dueno)
        self.assertEqual(self.post_ajax().status_code, 200)
        self.assertFalse(CuentaCliente.objects.exists())

    def test_post_ajax_valido_deja_el_aviso_para_el_toast_tras_recargar(self):
        self.post_ajax()
        html = self.client.get(reverse('lista_clientes')).content.decode()
        self.assertIn('Cliente \\u0022Carla Ruiz\\u0022 creado exitosamente.', html)  # escapejs de base.html

    # --- POST inválido ---
    def test_post_ajax_invalido_responde_400_con_errores_en_espanol_y_no_crea(self):
        respuesta = self.post_ajax({**DATOS, 'nombre': 'Carla 123', 'ruc_cedula': '123'})
        self.assertEqual(respuesta.status_code, 400)
        datos = respuesta.json()
        self.assertFalse(datos['ok'])
        self.assertEqual(datos['errores']['nombre'], ['El nombre solo debe contener letras y espacios.'])
        self.assertEqual(datos['errores']['ruc_cedula'], ['La Cédula debe tener exactamente 10 dígitos.'])
        self.assertFalse(Cliente.objects.exists())
        self.assertFalse(CuentaCliente.objects.exists())

    def test_post_ajax_invalido_no_deja_avisos_pendientes(self):
        self.post_ajax({**DATOS, 'ruc_cedula': '123'})
        html = self.client.get(reverse('lista_clientes')).content.decode()
        self.assertNotIn('exactamente 10 dígitos', html)

    # --- permisos ---
    def empleado(self, permisos):
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Cargo', permisos_detallados={'clientes': permisos})
        cargo.modulos_permitidos.add(ModuloSaaS.objects.get(codigo='clientes'))
        usuario = User.objects.create_user('emp-modal-cli', password='Clave-prueba-123')
        UserProfile.objects.update_or_create(
            user=usuario, defaults={'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo})
        self.client.force_login(usuario)

    def test_empleado_sin_crear_queda_bloqueado_en_get_y_post(self):
        self.empleado(['ver'])
        self.assertEqual(self.client.get(self.url, **AJAX).status_code, 403)
        self.assertEqual(self.post_ajax().status_code, 403)
        self.assertFalse(Cliente.objects.exists())

    def test_empleado_con_crear_puede_usar_el_modal(self):
        self.empleado(['ver', 'crear'])
        self.assertEqual(self.post_ajax().status_code, 200)
        self.assertEqual(Cliente.objects.get().empresas.get(), self.empresa)

    # --- la página completa sigue igual ---
    def test_pagina_completa_get_sigue_mostrando_el_formulario_con_el_menu(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Crear Nuevo Cliente')
        self.assertContains(respuesta, 'ds-shell')
        self.assertContains(respuesta, 'name="ruc_cedula"')
        self.assertContains(respuesta, 'Guardar Cliente')

    def test_pagina_completa_post_valido_crea_y_redirige(self):
        respuesta = self.client.post(self.url, DATOS)
        self.assertRedirects(respuesta, reverse('lista_clientes'))
        self.assertTrue(CuentaCliente.objects.filter(empresa=self.empresa, cedula='1714616123').exists())

    def test_pagina_completa_post_invalido_vuelve_a_mostrar_el_formulario(self):
        respuesta = self.client.post(self.url, {**DATOS, 'ruc_cedula': '123'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Crear Nuevo Cliente')
        self.assertFalse(Cliente.objects.exists())

    # --- la lista trae el modal ---
    def test_la_lista_trae_el_modal_y_el_boton_que_lo_abre(self):
        html = self.client.get(reverse('lista_clientes')).content.decode()
        self.assertIn('id="modalCrearRecurso"', html)
        self.assertIn(f'data-url-formulario="{self.url}"', html)
        self.assertIn(f'href="{self.url}" class="btn btn-light btn-lg shadow-sm" data-modal-crear="cliente"', html)

    def test_el_menu_lateral_apunta_a_la_lista_con_nuevo_1_y_conserva_el_href(self):
        html = self.client.get(reverse('lista_productos')).content.decode()
        self.assertIn(f'href="{self.url}"', html)
        self.assertIn(f'data-modal-crear="cliente" data-nuevo-url="{reverse("lista_clientes")}?nuevo=1"', html)
