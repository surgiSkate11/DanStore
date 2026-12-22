"""Compra robusta T2 (S5): cédula y RUC con dígito verificador en el formulario del cliente."""
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from clientes.forms import ClienteForm
from clientes.models import Cliente
from clientes.validadores import (
    MENSAJE_CEDULA_RUC_INVALIDO, es_cedula_valida, es_identificacion_valida, es_ruc_valido,
)
from empresas.testing import crear_empresa_con_dueno

CEDULAS_VALIDAS = ['1710034065', '0926687856', '0102030400', '2222222222', '1714616123']
RUC_NATURAL = '1710034065001'
RUC_SOCIEDAD = '1790016919001'
RUC_PUBLICO = '1760003410001'


class ValidadoresTests(SimpleTestCase):
    def test_cedulas_validas(self):
        for cedula in CEDULAS_VALIDAS:
            with self.subTest(cedula=cedula):
                self.assertTrue(es_cedula_valida(cedula))

    def test_cedula_con_digito_verificador_malo(self):
        for cedula in ('1710034066', '0102030405', '1712345678'):
            with self.subTest(cedula=cedula):
                self.assertFalse(es_cedula_valida(cedula))

    def test_cedula_con_provincia_o_tercer_digito_fuera_de_rango(self):
        for cedula in ('2510034065', '0010034065', '1760034065', '1790034065'):
            with self.subTest(cedula=cedula):
                self.assertFalse(es_cedula_valida(cedula))

    def test_cedula_con_largo_o_caracteres_incorrectos(self):
        for cedula in ('', '171003406', '17100340655', '17100340a5', 'x710034065'):
            with self.subTest(cedula=cedula):
                self.assertFalse(es_cedula_valida(cedula))

    def test_acepta_espacios_y_guiones_al_escribir(self):
        self.assertTrue(es_cedula_valida('171003406-5'))
        self.assertTrue(es_cedula_valida(' 1710034065 '))

    def test_rucs_validos_de_persona_natural_sociedad_y_sector_publico(self):
        for ruc in (RUC_NATURAL, RUC_SOCIEDAD, RUC_PUBLICO):
            with self.subTest(ruc=ruc):
                self.assertTrue(es_ruc_valido(ruc))

    def test_rucs_invalidos(self):
        malos = {
            '1710034066001': 'cédula base inválida',
            '1710034065000': 'establecimiento 000',
            '1790016918001': 'módulo 11 de sociedad',
            '1790016919000': 'establecimiento 000 de sociedad',
            '1760003420001': 'módulo 11 público',
            '1760003410000': 'establecimiento 0000 público',
            '1770034065001': 'tercer dígito 7',
            '171003406500': 'largo 12',
            '17100340650011': 'largo 14',
        }
        for ruc, motivo in malos.items():
            with self.subTest(motivo=motivo):
                self.assertFalse(es_ruc_valido(ruc))

    def test_el_consumidor_final_siempre_es_valido(self):
        for valor in ('9999999999999', '9999999999'):
            self.assertTrue(es_identificacion_valida(valor))
        self.assertFalse(es_identificacion_valida('99999'))

    def test_un_ruc_no_pasa_por_cedula_ni_al_reves(self):
        self.assertFalse(es_cedula_valida(RUC_NATURAL))
        self.assertFalse(es_ruc_valido('1710034065'))


class ClienteFormTests(TestCase):
    def datos(self, **extra):
        datos = {'nombre': 'Ana Pérez', 'ruc_cedula': '1710034065', 'tipo_identificacion': 'cedula'}
        datos.update(extra)
        return datos

    def test_acepta_cedula_y_ruc_validos(self):
        for numero, tipo in (('1710034065', 'cedula'), (RUC_SOCIEDAD, 'ruc'), (RUC_PUBLICO, 'ruc')):
            with self.subTest(numero=numero):
                formulario = ClienteForm(self.datos(ruc_cedula=numero, tipo_identificacion=tipo))
                self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_rechaza_una_cedula_con_digito_verificador_malo(self):
        formulario = ClienteForm(self.datos(ruc_cedula='1710034066'))
        self.assertFalse(formulario.is_valid())
        self.assertEqual(formulario.errors['ruc_cedula'], [MENSAJE_CEDULA_RUC_INVALIDO])

    def test_rechaza_un_ruc_malo(self):
        formulario = ClienteForm(self.datos(ruc_cedula='1790016918001', tipo_identificacion='ruc'))
        self.assertEqual(formulario.errors['ruc_cedula'], [MENSAJE_CEDULA_RUC_INVALIDO])

    def test_los_mensajes_de_largo_siguen_igual(self):
        self.assertEqual(
            ClienteForm(self.datos(ruc_cedula='12345')).errors['ruc_cedula'],
            ['La Cédula debe tener exactamente 10 dígitos.'])
        self.assertEqual(
            ClienteForm(self.datos(ruc_cedula='12345', tipo_identificacion='ruc')).errors['ruc_cedula'],
            ['El RUC debe tener exactamente 13 dígitos.'])

    def test_el_consumidor_final_y_las_cedulas_temporales_del_sistema_siguen_valiendo(self):
        for valor in ('9999999999999', '9999999999', 'SYS-ab12'):
            with self.subTest(valor=valor):
                tipo = 'ruc' if len(valor) == 13 else 'cedula'
                formulario = ClienteForm(self.datos(ruc_cedula=valor, tipo_identificacion=tipo))
                self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_editar_un_cliente_anterior_con_numero_viejo_sin_cambiarlo_sigue_permitido(self):
        viejo = Cliente.objects.create(nombre='Viejo', ruc_cedula='1112223334')
        formulario = ClienteForm(self.datos(nombre='Viejo Cambiado', ruc_cedula='1112223334'), instance=viejo)
        self.assertTrue(formulario.is_valid(), formulario.errors)
        cambiado = ClienteForm(self.datos(ruc_cedula='1112223335'), instance=viejo)
        self.assertEqual(cambiado.errors['ruc_cedula'], [MENSAJE_CEDULA_RUC_INVALIDO])

    def test_una_cedula_repetida_sigue_avisando_que_ya_existe(self):
        Cliente.objects.create(nombre='Otro', ruc_cedula='1710034065')
        self.assertEqual(
            ClienteForm(self.datos()).errors['ruc_cedula'],
            ['Ya existe otro cliente registrado con esta Cédula/RUC.'])

    def test_la_vista_de_crear_cliente_rechaza_una_cedula_falsa_sin_guardar(self):
        empresa, dueno = crear_empresa_con_dueno('panaderia')
        self.client.force_login(dueno)
        respuesta = self.client.post(reverse('crear_cliente'), self.datos(ruc_cedula='1710034066'))
        self.assertFalse(Cliente.objects.filter(ruc_cedula='1710034066').exists())
        self.assertContains(respuesta, MENSAJE_CEDULA_RUC_INVALIDO)
