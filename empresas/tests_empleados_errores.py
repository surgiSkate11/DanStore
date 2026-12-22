from unittest import mock

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from usuarios.models import RolEmpresa, UserProfile

from .testing import crear_empresa_con_dueno

MSG_DUPLICADO = 'Ese usuario o correo ya existe'
MSG_GENERICO = 'No se pudo crear el empleado. Inténtalo de nuevo.'


class CrearEmpleadoErroresEnEspanolTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('errores-empleado')
        self.rol = RolEmpresa.objects.create(empresa=self.empresa, nombre='Cajero')
        self.client.force_login(self.dueno)
        self.url = reverse('lista_empleados')

    def crear(self, **extra):
        datos = {'action': 'crear', 'username': 'nuevo_emp', 'email': 'nuevo@example.com',
                 'password': 'Clave-segura-9271', 'rol_id': self.rol.id}
        datos.update(extra)
        return self.client.post(self.url, datos)

    def textos(self, resp):
        return [str(m) for m in get_messages(resp.wsgi_request)]

    def test_crear_empleado_correcto_sigue_igual(self):
        resp = self.crear()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.textos(resp), ['Empleado nuevo_emp añadido exitosamente.'])
        self.assertTrue(UserProfile.objects.filter(user__username='nuevo_emp', empresa=self.empresa, rol='employee').exists())

    def test_usuario_repetido_dice_que_ya_existe(self):
        User.objects.create_user('nuevo_emp', 'otro@example.com', 'Clave-prueba-123')
        resp = self.crear()
        self.assertEqual(self.textos(resp), [MSG_DUPLICADO])
        self.assertEqual(User.objects.filter(username='nuevo_emp').count(), 1)

    def test_error_inesperado_muestra_mensaje_en_espanol_y_registra_el_detalle(self):
        detalle = 'connection to server at "db-interno" failed'
        with mock.patch('usuarios.models.UserProfile.objects.get_or_create', side_effect=RuntimeError(detalle)):
            with self.assertLogs('empresas.views', level='WARNING') as logs:
                resp = self.crear()
        textos = self.textos(resp)
        self.assertEqual(textos, [MSG_GENERICO])
        self.assertNotIn(detalle, ' '.join(textos))
        self.assertTrue(any(detalle in linea for linea in logs.output), logs.output)
        # La transacción se revierte: no queda un usuario a medias.
        self.assertFalse(User.objects.filter(username='nuevo_emp').exists())
