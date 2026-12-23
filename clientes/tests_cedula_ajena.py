"""Cédula/RUC que ya es de un cliente de OTRA empresa: aviso genérico, sin crear nada ni revelar de quién es."""
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from clientes.forms import ClienteForm
from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno

CEDULA = '1710034065'
OTRA_CEDULA = '1713175071'
MENSAJE_GENERICO = 'Esa cédula o RUC ya está registrada. Revisa el número o búscalo en tus clientes.'
MENSAJE_MISMA_EMPRESA = 'Ya existe otro cliente registrado con esta Cédula/RUC.'
AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


class CedulaDeOtraEmpresaTests(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('ajena-a')
        self.otra, _ = crear_empresa_con_dueno('ajena-b')
        self.client.force_login(self.dueno)

    def cliente(self, empresa, cedula=CEDULA, nombre='Carlos Ajeno'):
        cliente = Cliente.objects.create(nombre=nombre, ruc_cedula=cedula, email='ajeno@example.com', telefono='0991234567')
        cliente.empresas.add(empresa)
        return cliente

    def datos(self, **extra):
        datos = {'nombre': 'Marta Vera', 'tipo_identificacion': 'cedula', 'ruc_cedula': CEDULA,
                 'telefono': '', 'email': '', 'direccion': '', 'notas': ''}
        datos.update(extra)
        return datos

    def textos(self, respuesta):
        return ' '.join(str(m) for m in get_messages(respuesta.wsgi_request))

    # --- formulario ---
    def test_formulario_con_cedula_de_otra_empresa_da_el_mensaje_generico(self):
        self.cliente(self.otra)
        formulario = ClienteForm(self.datos(), empresa=self.empresa)
        self.assertEqual(formulario.errors['ruc_cedula'], [MENSAJE_GENERICO])

    def test_formulario_con_cedula_de_la_misma_empresa_conserva_el_aviso_de_siempre(self):
        self.cliente(self.empresa)
        formulario = ClienteForm(self.datos(), empresa=self.empresa)
        self.assertEqual(formulario.errors['ruc_cedula'], [MENSAJE_MISMA_EMPRESA])

    # --- crear (página completa) ---
    def test_crear_con_cedula_de_otra_empresa_avisa_sin_crear_ni_mencionar_otra_empresa(self):
        ajeno = self.cliente(self.otra)
        antes = Cliente.objects.count()
        respuesta = self.client.post(reverse('crear_cliente'), self.datos())
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Cliente.objects.count(), antes)
        self.assertIn(MENSAJE_GENERICO, self.textos(respuesta))
        contenido = (self.textos(respuesta) + respuesta.content.decode()).lower()
        self.assertNotIn('otra empresa', contenido)
        self.assertNotIn('carlos ajeno', contenido)
        self.assertNotIn('ajeno@example.com', contenido)
        self.assertEqual(list(ajeno.empresas.all()), [self.otra])

    def test_crear_con_cedula_de_la_misma_empresa_conserva_el_aviso_de_siempre(self):
        self.cliente(self.empresa)
        antes = Cliente.objects.count()
        respuesta = self.client.post(reverse('crear_cliente'), self.datos())
        self.assertEqual(Cliente.objects.count(), antes)
        self.assertIn(MENSAJE_MISMA_EMPRESA, self.textos(respuesta))
        self.assertNotIn(MENSAJE_GENERICO, self.textos(respuesta))

    def test_crear_nuevo_con_cedula_libre_sigue_funcionando(self):
        respuesta = self.client.post(reverse('crear_cliente'), self.datos())
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(Cliente.objects.get(ruc_cedula=CEDULA).empresas.get(), self.empresa)

    # --- crear (modal) ---
    def test_modal_con_cedula_de_otra_empresa_responde_400_generico_y_no_crea(self):
        self.cliente(self.otra)
        antes = Cliente.objects.count()
        respuesta = self.client.post(reverse('crear_cliente'), self.datos(), **AJAX)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(respuesta.json()['errores']['ruc_cedula'], [MENSAJE_GENERICO])
        self.assertEqual(Cliente.objects.count(), antes)
        self.assertNotIn('otra empresa', respuesta.content.decode().lower())

    # --- editar ---
    def test_editar_un_cliente_propio_sigue_funcionando(self):
        propio = self.cliente(self.empresa, nombre='Carlos Propio')
        respuesta = self.client.post(reverse('editar_cliente', args=[propio.pk]), self.datos(nombre='Carlos Nuevo'))
        self.assertEqual(respuesta.status_code, 302)
        propio.refresh_from_db()
        self.assertEqual((propio.nombre, propio.ruc_cedula), ('Carlos Nuevo', CEDULA))

    def test_editar_con_la_cedula_de_otra_empresa_avisa_generico_y_no_cambia_nada(self):
        self.cliente(self.otra)
        propio = self.cliente(self.empresa, cedula=OTRA_CEDULA, nombre='Carlos Propio')
        respuesta = self.client.post(reverse('editar_cliente', args=[propio.pk]), self.datos(nombre='Cambiado'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(MENSAJE_GENERICO, self.textos(respuesta))
        self.assertNotIn('otra empresa', self.textos(respuesta).lower())
        propio.refresh_from_db()
        self.assertEqual((propio.nombre, propio.ruc_cedula), ('Carlos Propio', OTRA_CEDULA))
