"""Tienda T3 (S2, S1): compra como invitado primero y «Guardar mis datos para la próxima» tras el pedido."""
from unittest import mock

from django.urls import reverse

from clientes.models import CuentaCliente
from empresas.models import AjustesTienda
from empresas.testing import crear_empresa_con_dueno

from .models import Venta
from .tests_checkout_tienda import CLAVE, Base

MSG_NO_CREADA = 'No pudimos crear la cuenta con esos datos. Si ya te registraste antes, ingresa con tu correo.'


class InvitadoPrimeroTests(Base):
    def setUp(self):
        super().setUp()
        self.enviados = []
        parche = mock.patch('clientes.verificacion.enviar_transaccional',
                            side_effect=lambda c, d, ctx: self.enviados.append(ctx) or True)
        parche.start()
        self.addCleanup(parche.stop)
        self.url_registro = reverse('tienda_registro', args=[self.empresa.slug])
        self.url_verificar = reverse('tienda_registro_verificar', args=[self.empresa.slug])

    def registro_datos(self, **extra):
        datos = {'nombre': 'Ana Pérez', 'telefono': '0991234567', 'email': 'nueva@example.com', 'cedula': '',
                 'password': CLAVE, 'password2': CLAVE, 'acepta_terminos': 'on'}
        datos.update(extra)
        return datos

    def test_una_tienda_nueva_deja_comprar_como_invitado_sin_configurar_nada(self):
        self.assertFalse(AjustesTienda.de(self.empresa).exige_cuenta)
        self.assertEqual(self.pedir().status_code, 201)

    def test_el_invitado_recibe_el_enlace_para_guardar_sus_datos(self):
        respuesta = self.pedir()
        venta = Venta.objects.get()
        self.assertEqual(respuesta.json()['guardar_url'], f'{self.url_registro}?pedido={venta.token}')
        self.assertIsNone(venta.cuenta_cliente)

    def test_quien_ya_ingreso_no_ve_el_enlace_de_guardar(self):
        self.ingresar()
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 201)
        self.assertNotIn('guardar_url', respuesta.json())

    def test_el_enlace_trae_nombre_y_telefono_del_pedido(self):
        self.pedir(nombre='Luz Mora', telefono='0987000111')
        respuesta = self.client.get(self.pedir_url())
        self.assertContains(respuesta, 'value="Luz Mora"')
        self.assertContains(respuesta, 'value="0987000111"')
        self.assertContains(respuesta, f'value="{Venta.objects.get().token}"')

    def pedir_url(self):
        return f'{self.url_registro}?pedido={Venta.objects.latest("pk").token}'

    def test_un_token_que_no_es_de_esta_sesion_no_trae_datos(self):
        self.pedir(nombre='Luz Mora')
        ajeno = type(self.client)()
        respuesta = ajeno.get(self.pedir_url())
        self.assertNotContains(respuesta, 'Luz Mora')
        self.assertNotContains(respuesta, 'name="pedido"')

    def test_al_activar_la_cuenta_el_pedido_queda_ligado_a_ella(self):
        self.pedir(nombre='Luz Mora', telefono='0987000111')
        venta = Venta.objects.get()
        self.client.post(self.url_registro, self.registro_datos(nombre='Luz Mora', pedido=str(venta.token)))
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente)  # todavía sin verificar el correo
        self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': self.enviados[-1]['codigo']})
        venta.refresh_from_db()
        self.assertEqual(venta.cuenta_cliente, CuentaCliente.objects.get(email='nueva@example.com'))

    def test_un_pedido_de_otra_sesion_no_se_liga(self):
        self.pedir()
        venta = Venta.objects.get()
        otro = type(self.client)()
        otro.post(self.url_registro, self.registro_datos(pedido=str(venta.token)))
        otro.post(self.url_verificar, {'accion': 'verificar', 'codigo': self.enviados[-1]['codigo']})
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente)

    def test_un_pedido_de_otra_tienda_no_se_liga(self):
        self.pedir()
        venta = Venta.objects.get()
        Venta.objects.filter(pk=venta.pk).update(empresa=self.otra)
        self.client.post(self.url_registro, self.registro_datos(pedido=str(venta.token)))
        self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': self.enviados[-1]['codigo']})
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente)

    def test_si_el_correo_ya_tiene_cuenta_no_se_duplica_y_se_ofrece_ingresar(self):
        self.pedir()
        venta = Venta.objects.get()
        respuesta = self.client.post(self.url_registro, self.registro_datos(email='ana@example.com',
                                                                            pedido=str(venta.token)))
        self.assertContains(respuesta, MSG_NO_CREADA)
        self.assertContains(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]))
        self.assertEqual(CuentaCliente.objects.filter(empresa=self.empresa).count(), 1)
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente)

    def test_la_tienda_pone_la_compra_como_invitado_primero_y_ingresar_en_segundo_lugar(self):
        pagina = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        self.assertIn('Comprar como invitado', pagina)
        self.assertIn('Guardar mis datos para la próxima', pagina)
        self.assertLess(pagina.index('id="btnPedido"'), pagina.index('Ya tengo cuenta'))
