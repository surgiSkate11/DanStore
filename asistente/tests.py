from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory, TestCase

from empresas.models import Empresa

from .admin import CanalWhatsAppAdmin, CanalWhatsAppForm
from .models import CanalWhatsApp

TOKEN = 'EAAG-token-secreto-de-prueba-123456'


def crear_canal(empresa, **extra):
    datos = dict(empresa=empresa, phone_number_id='1234567890', token=TOKEN, numero_dueno='593991234567')
    datos.update(extra)
    return CanalWhatsApp.objects.create(**datos)


def token_crudo(pk):
    with connection.cursor() as cursor:
        cursor.execute('SELECT token FROM asistente_canalwhatsapp WHERE id = %s', [pk])
        return cursor.fetchone()[0]


class CanalBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa_a = Empresa.objects.create(nombre='Tienda A', slug='tienda-a')
        cls.empresa_b = Empresa.objects.create(nombre='Tienda B', slug='tienda-b')
        cls.super = User.objects.create_superuser('root', 'root@example.com', 'Clave-prueba-123')
        cls.staff = User.objects.create_user('staff', password='Clave-prueba-123', is_staff=True)

    def model_admin(self):
        return CanalWhatsAppAdmin(CanalWhatsApp, admin.site)

    def request(self, user):
        request = RequestFactory().get('/gestion/')
        request.user = user
        return request

    def datos_form(self, **extra):
        datos = {
            'empresa': self.empresa_a.pk, 'phone_number_id': '555', 'numero_dueno': '+593 98 000 1111',
            'activo': 'on', 'token_nuevo': '',
        }
        datos.update(extra)
        return datos


class TokenCifradoTests(CanalBase):
    def test_token_se_guarda_cifrado_y_se_lee_descifrado(self):
        canal = crear_canal(self.empresa_a)
        crudo = token_crudo(canal.pk)
        self.assertNotEqual(crudo, TOKEN)
        self.assertNotIn(TOKEN, crudo)
        self.assertEqual(CanalWhatsApp.objects.get(pk=canal.pk).token, TOKEN)

    def test_token_no_sale_en_str_ni_repr(self):
        canal = crear_canal(self.empresa_a)
        self.assertNotIn(TOKEN, str(canal))
        self.assertNotIn(TOKEN, repr(canal))
        self.assertIn('Tienda A', str(canal))


class NumeroDuenoTests(CanalBase):
    def nuevo(self, numero):
        return CanalWhatsApp(
            empresa=self.empresa_a, phone_number_id='123', token=TOKEN, numero_dueno=numero,
        )

    def test_normaliza_a_solo_digitos(self):
        canal = self.nuevo('+593 99 123 4567')
        canal.full_clean()
        canal.save()
        self.assertEqual(CanalWhatsApp.objects.get(pk=canal.pk).numero_dueno, '593991234567')

    def test_rechaza_letras_con_mensaje_en_espanol(self):
        with self.assertRaises(ValidationError) as ctx:
            self.nuevo('+593 99 abc 4567').full_clean()
        self.assertEqual(
            ctx.exception.message_dict['numero_dueno'],
            ['Ingresa el número de WhatsApp en formato internacional, solo dígitos '
             '(por ejemplo +593 99 123 4567): entre 8 y 15 dígitos.'],
        )

    def test_rechaza_numero_corto_vacio_o_demasiado_largo(self):
        for malo in ('12345', '', '1' * 16):
            with self.assertRaises(ValidationError, msg=malo) as ctx:
                self.nuevo(malo).full_clean()
            self.assertIn('numero_dueno', ctx.exception.message_dict, malo)


class UnCanalPorEmpresaTests(CanalBase):
    def test_segundo_canal_de_la_misma_empresa_falla(self):
        crear_canal(self.empresa_a)
        with self.assertRaises(IntegrityError), transaction.atomic():
            crear_canal(self.empresa_a, phone_number_id='999')
        self.assertEqual(CanalWhatsApp.objects.filter(empresa=self.empresa_a).count(), 1)


class DeEmpresaTests(CanalBase):
    def test_devuelve_solo_el_canal_activo_propio(self):
        canal_a = crear_canal(self.empresa_a)
        crear_canal(self.empresa_b, phone_number_id='777')
        self.assertEqual(CanalWhatsApp.de_empresa(self.empresa_a), canal_a)

    def test_none_si_esta_inactivo(self):
        crear_canal(self.empresa_a, activo=False)
        self.assertIsNone(CanalWhatsApp.de_empresa(self.empresa_a))

    def test_none_si_la_empresa_no_tiene_canal_aunque_otra_si(self):
        crear_canal(self.empresa_a)
        self.assertIsNone(CanalWhatsApp.de_empresa(self.empresa_b))

    def test_none_si_no_hay_empresa(self):
        crear_canal(self.empresa_a)
        self.assertIsNone(CanalWhatsApp.de_empresa(None))


class AdminTokenTests(CanalBase):
    def test_formulario_de_detalle_no_incluye_ni_muestra_el_token(self):
        canal = crear_canal(self.empresa_a)
        model_admin = self.model_admin()
        request = self.request(self.super)
        form = model_admin.get_form(request, canal)(instance=canal)
        self.assertNotIn('token', form.fields)
        self.assertNotIn('token', model_admin.get_fields(request, canal))
        self.assertNotIn(TOKEN, form.as_p())

    def test_listado_no_tiene_columna_de_token(self):
        canal = crear_canal(self.empresa_a)
        model_admin = self.model_admin()
        self.assertNotIn('token', model_admin.list_display)
        for columna in model_admin.list_display:
            valor = getattr(canal, columna)
            self.assertNotIn(TOKEN, str(valor))

    def test_paginas_del_admin_no_muestran_el_token_si_estan_montadas(self):
        from django.urls import NoReverseMatch, reverse
        canal = crear_canal(self.empresa_a)
        self.client.force_login(self.super)
        try:
            urls = [
                reverse('admin:asistente_canalwhatsapp_changelist'),
                reverse('admin:asistente_canalwhatsapp_change', args=[canal.pk]),
            ]
        except NoReverseMatch:
            self.skipTest('El admin no está montado en las URLs de prueba.')
        for url in urls:
            respuesta = self.client.get(url, follow=True)
            self.assertNotIn(TOKEN, respuesta.content.decode(), url)

    def test_widget_del_token_es_de_contrasena_y_no_renderiza_valor(self):
        form = CanalWhatsAppForm(data=self.datos_form(token_nuevo=TOKEN))
        html = str(form['token_nuevo'])
        self.assertIn('type="password"', html)
        self.assertNotIn(TOKEN, html)

    def test_token_en_blanco_al_editar_conserva_el_anterior(self):
        canal = crear_canal(self.empresa_a)
        model_admin = self.model_admin()
        request = self.request(self.super)
        form = model_admin.get_form(request, canal)(data=self.datos_form(token_nuevo=''), instance=canal)
        self.assertTrue(form.is_valid(), form.errors)
        model_admin.save_model(request, form.instance, form, change=True)
        canal = CanalWhatsApp.objects.get(pk=canal.pk)
        self.assertEqual(canal.token, TOKEN)
        self.assertEqual(canal.phone_number_id, '555')
        self.assertEqual(canal.numero_dueno, '593980001111')

    def test_token_nuevo_al_editar_reemplaza_el_anterior(self):
        canal = crear_canal(self.empresa_a)
        model_admin = self.model_admin()
        request = self.request(self.super)
        form = model_admin.get_form(request, canal)(
            data=self.datos_form(token_nuevo='otro-token'), instance=canal,
        )
        self.assertTrue(form.is_valid(), form.errors)
        model_admin.save_model(request, form.instance, form, change=True)
        self.assertEqual(CanalWhatsApp.objects.get(pk=canal.pk).token, 'otro-token')

    def test_token_es_obligatorio_al_crear_y_el_error_no_lo_filtra(self):
        form = CanalWhatsAppForm(data=self.datos_form(token_nuevo=''))
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors['token_nuevo'], ['Ingresa el token de acceso del canal.'])
        self.assertEqual(CanalWhatsApp.objects.count(), 0)

    def test_crear_desde_el_admin_guarda_token_cifrado(self):
        model_admin = self.model_admin()
        request = self.request(self.super)
        form = model_admin.get_form(request)(data=self.datos_form(token_nuevo=TOKEN))
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        model_admin.save_model(request, obj, form, change=False)
        self.assertNotIn(TOKEN, token_crudo(obj.pk))
        self.assertEqual(CanalWhatsApp.objects.get(pk=obj.pk).token, TOKEN)


class AdminSoloSuperadminTests(CanalBase):
    def test_staff_sin_superusuario_no_ve_ni_agrega_ni_cambia_ni_borra(self):
        canal = crear_canal(self.empresa_a)
        model_admin = self.model_admin()
        request = self.request(self.staff)
        self.assertFalse(model_admin.has_module_permission(request))
        self.assertFalse(model_admin.has_view_permission(request))
        self.assertFalse(model_admin.has_view_permission(request, canal))
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request, canal))
        self.assertFalse(model_admin.has_delete_permission(request, canal))

    def test_staff_con_todos_los_permisos_del_modelo_tampoco(self):
        self.staff.user_permissions.set(Permission.objects.filter(content_type__app_label='asistente'))
        staff = User.objects.get(pk=self.staff.pk)
        request = self.request(staff)
        model_admin = self.model_admin()
        self.assertFalse(model_admin.has_module_permission(request))
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))

    def test_superusuario_si_tiene_acceso(self):
        model_admin = self.model_admin()
        request = self.request(self.super)
        self.assertTrue(model_admin.has_module_permission(request))
        self.assertTrue(model_admin.has_view_permission(request))
        self.assertTrue(model_admin.has_add_permission(request))
        self.assertTrue(model_admin.has_change_permission(request))
