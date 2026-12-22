"""ClienteForm con empresa: la cédula/RUC repetida solo se detecta entre los clientes de ESA empresa."""
from django.test import TestCase

from clientes.forms import ClienteForm
from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno

CEDULA = '1710034065'
MENSAJE_REPETIDA = 'Ya existe otro cliente registrado con esta Cédula/RUC.'


class CedulaRepetidaPorEmpresaTests(TestCase):
    def setUp(self):
        self.empresa_a, _ = crear_empresa_con_dueno('cedula-a')
        self.empresa_b, _ = crear_empresa_con_dueno('cedula-b')

    def datos(self, **extra):
        datos = {'nombre': 'Marta Vera', 'tipo_identificacion': 'cedula', 'ruc_cedula': CEDULA}
        datos.update(extra)
        return datos

    def cliente(self, empresa, cedula=CEDULA, nombre='Existente'):
        cliente = Cliente.objects.create(nombre=nombre, ruc_cedula=cedula, email='ajeno@example.com', telefono='0991234567')
        cliente.empresas.add(empresa)
        return cliente

    def test_repetida_en_la_misma_empresa_avisa_que_ya_existe(self):
        self.cliente(self.empresa_a)
        formulario = ClienteForm(self.datos(), empresa=self.empresa_a)
        self.assertEqual(formulario.errors['ruc_cedula'], [MENSAJE_REPETIDA])

    def test_existente_solo_en_otra_empresa_da_el_aviso_generico_sin_revelar_nada(self):
        # La cédula es única en todo el sistema: se rechaza antes de guardar, sin decir de quién es.
        self.cliente(self.empresa_b)
        formulario = ClienteForm(self.datos(), empresa=self.empresa_a)
        self.assertEqual(
            formulario.errors['ruc_cedula'],
            ['Esa cédula o RUC ya está registrada. Revisa el número o búscalo en tus clientes.'])
        textos = ' '.join(str(e) for lista in formulario.errors.values() for e in lista).lower()
        self.assertNotIn('empresa', textos)

    def test_editar_un_cliente_no_choca_consigo_mismo(self):
        propio = self.cliente(self.empresa_a)
        formulario = ClienteForm(self.datos(nombre='Nuevo Nombre'), instance=propio, empresa=self.empresa_a)
        self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_editar_con_la_cedula_de_otro_cliente_de_la_misma_empresa_avisa(self):
        self.cliente(self.empresa_a)
        otro = self.cliente(self.empresa_a, cedula='1713175071', nombre='Otro')
        formulario = ClienteForm(self.datos(), instance=otro, empresa=self.empresa_a)
        self.assertEqual(formulario.errors['ruc_cedula'], [MENSAJE_REPETIDA])

    def test_sin_empresa_se_mantiene_la_comprobacion_global_de_antes(self):
        self.cliente(self.empresa_b)
        self.assertEqual(ClienteForm(self.datos()).errors['ruc_cedula'], [MENSAJE_REPETIDA])
