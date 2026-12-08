"""El token del canal nunca debe poder salir en una página de error (RS-03, D2)."""
from django.contrib.auth.models import User
from django.contrib import admin
from django.test import RequestFactory, TestCase

from empresas.models import Empresa

from .admin import CanalWhatsAppAdmin
from .models import CanalWhatsApp


class TokenSensibleEnElAdminTests(TestCase):
    """Se llaman las vistas del admin directamente: el sitio exige un dispositivo OTP verificado."""

    @classmethod
    def setUpTestData(cls):
        cls.empresa = Empresa.objects.create(nombre='Tienda A', slug='tienda-a')
        cls.root = User.objects.create_superuser('root', 'root@example.com', 'Clave-prueba-123')
        cls.canal = CanalWhatsApp.objects.create(
            empresa=cls.empresa, phone_number_id='1234567890', token='tok-falso-123', numero_dueno='593991234567',
        )

    def peticion_post(self, datos):
        peticion = RequestFactory().post('/gestion/asistente/canalwhatsapp/', datos)
        self.root.is_verified = lambda: True  # como un superusuario con OTP ya verificado
        peticion.user = self.root
        peticion._dont_enforce_csrf_checks = True
        return peticion

    def model_admin(self):
        return CanalWhatsAppAdmin(CanalWhatsApp, admin.site)

    def test_la_vista_de_alta_marca_token_nuevo_como_parametro_sensible(self):
        peticion = self.peticion_post({'token_nuevo': 'tok-secreto-1'})
        respuesta = self.model_admin().add_view(peticion)
        self.assertEqual(respuesta.status_code, 200)  # el formulario vuelve con errores: faltan campos
        self.assertEqual(list(peticion.sensitive_post_parameters), ['token_nuevo'])

    def test_la_vista_de_edicion_marca_token_nuevo_como_parametro_sensible(self):
        peticion = self.peticion_post({'token_nuevo': 'tok-secreto-2', 'phone_number_id': ''})
        respuesta = self.model_admin().change_view(peticion, str(self.canal.pk))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(list(peticion.sensitive_post_parameters), ['token_nuevo'])
