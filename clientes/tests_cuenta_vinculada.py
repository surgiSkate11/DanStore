"""Referidos R2e (L16): dentro de una tienda se reconoce al comprador global que ya está vinculado a ESA tienda.

Decisión del dueño: «Sí, si ya está vinculado a ese negocio». `cuenta_de_la_sesion` cae a
`megasistema.enlace.cuenta_vinculada` solo cuando no hay sesión de la tienda; nunca crea el vínculo ni usa la cuenta
de otro negocio.
"""
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.urls import reverse
from django.utils import timezone

from megasistema.models import Comprador, VinculoComprador
from ventas.models import Venta
from ventas.tests_checkout_tienda import Base

from .cuentas import cuenta_de_la_sesion
from .models import CuentaCliente, DireccionEntrega


class VinculadaBase(Base):
    def comprador(self, email='global@example.com'):
        return Comprador.objects.create(email=email, nombre='Ana Global', telefono='0991234567',
                                        password=make_password('Comprador-clave-123'), activo=True,
                                        verificado_en=timezone.now())

    def vincular(self, comprador, cuenta=None):
        return VinculoComprador.objects.create(comprador=comprador, cuenta=cuenta or self.cuenta)

    def entrar_global(self, comprador):
        sesion = self.client.session
        sesion['comprador_id'] = comprador.pk
        sesion.save()

    def tienda(self, empresa=None):
        return self.client.get(reverse('tienda_publica', args=[(empresa or self.empresa).slug]))

    def direccion(self, **extra):
        datos = dict(alias='Casa', direccion='Av. Siempre Viva 123', referencia='', zona=self.zona)
        datos.update(extra)
        return DireccionEntrega.objects.create(cuenta=self.cuenta, **datos)


class CuentaDeLaSesionTests(VinculadaBase):
    def peticion(self):
        pedido = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).wsgi_request
        return pedido

    def test_con_vinculo_activo_devuelve_la_cuenta_de_esa_tienda(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        self.assertEqual(cuenta_de_la_sesion(self.peticion(), self.empresa), self.cuenta)

    def test_sin_sesion_global_ni_de_tienda_no_hay_cuenta(self):
        self.vincular(self.comprador())
        self.assertIsNone(cuenta_de_la_sesion(self.peticion(), self.empresa))

    def test_con_sesion_global_pero_sin_vinculo_no_hay_cuenta_y_no_se_crea_nada(self):
        self.entrar_global(self.comprador())
        self.assertIsNone(cuenta_de_la_sesion(self.peticion(), self.empresa))
        self.assertFalse(VinculoComprador.objects.exists())
        self.assertEqual(CuentaCliente.objects.count(), 1)

    def test_un_vinculo_revocado_no_reconoce(self):
        comprador = self.comprador()
        VinculoComprador.objects.filter(pk=self.vincular(comprador).pk).update(revocado_en=timezone.now())
        self.entrar_global(comprador)
        self.assertIsNone(cuenta_de_la_sesion(self.peticion(), self.empresa))

    def test_una_cuenta_desactivada_no_reconoce(self):
        comprador = self.comprador()
        self.vincular(comprador)
        CuentaCliente.objects.filter(pk=self.cuenta.pk).update(activa=False)
        self.entrar_global(comprador)
        self.assertIsNone(cuenta_de_la_sesion(self.peticion(), self.empresa))

    def test_vinculado_a_la_tienda_x_es_invitado_en_la_tienda_y(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        peticion = self.client.get(reverse('tienda_publica', args=[self.otra.slug])).wsgi_request
        self.assertIsNone(cuenta_de_la_sesion(peticion, self.otra))

    def test_si_el_mega_sistema_falla_se_trata_como_invitado_y_la_tienda_sigue_abierta(self):
        self.entrar_global(self.comprador())
        with mock.patch('megasistema.enlace.cuenta_vinculada', side_effect=RuntimeError('falla')):
            with self.assertLogs('clientes.cuentas', level='ERROR'):
                pagina = self.tienda()
        self.assertContains(pagina, 'id="pedNombre"')

    def test_la_sesion_de_la_tienda_manda_sobre_el_vinculo(self):
        comprador = self.comprador()
        self.vincular(comprador)  # vinculado a la cuenta de Ana
        otra = CuentaCliente.objects.create(empresa=self.empresa, nombre='Luis', telefono='0990000000',
                                            email='luis@example.com')
        self.entrar_global(comprador)
        sesion = self.client.session
        sesion[f'tienda_cliente_{self.empresa.pk}'] = otra.pk
        sesion.save()
        self.assertEqual(cuenta_de_la_sesion(self.peticion(), self.empresa), otra)

    def test_una_sesion_de_tienda_invalida_sigue_sin_caer_al_vinculo_de_otra_tienda(self):
        sesion = self.client.session
        sesion[f'tienda_cliente_{self.empresa.pk}'] = 999999
        sesion.save()
        self.assertIsNone(cuenta_de_la_sesion(self.peticion(), self.empresa))


class CheckoutReconocidoTests(VinculadaBase):
    def test_el_comprador_vinculado_no_ve_nombre_ni_telefono_y_si_sus_direcciones(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        self.direccion(alias='Oficina', direccion='Calle del trabajo', predeterminada=True)
        pagina = self.tienda()
        self.assertNotContains(pagina, 'id="pedNombre"')
        self.assertNotContains(pagina, 'id="pedTelefono"')
        self.assertContains(pagina, 'id="pedDirSel"')
        self.assertContains(pagina, 'Oficina')

    def test_el_comprador_vinculado_pide_sin_nombre_ni_telefono_y_el_pedido_queda_a_su_cuenta(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        respuesta = self.client.post(self.url, {f'cantidad_{self.pan.pk}': '2', 'tipo_entrega': 'retiro',
                                                'metodo_pago': 'transferencia'})
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get()
        self.assertEqual(venta.cuenta_cliente, self.cuenta)
        self.assertEqual((venta.nombre_cliente, venta.telefono_contacto), ('Ana Pérez', '0991234567'))

    def test_el_comprador_sin_vinculo_es_invitado(self):
        self.entrar_global(self.comprador())
        pagina = self.tienda()
        self.assertContains(pagina, 'id="pedNombre"')
        self.assertContains(pagina, 'id="pedTelefono"')
        self.assertNotContains(pagina, 'id="pedDirSel"')

    def test_el_invitado_sin_vinculo_sigue_sin_poder_usar_una_direccion_guardada(self):
        self.entrar_global(self.comprador())
        guardada = self.direccion()
        respuesta = self.pedir(tipo_entrega='domicilio', direccion_id=str(guardada.pk))
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Venta.objects.exists())

    def test_vinculado_a_la_tienda_x_es_invitado_en_el_checkout_de_la_tienda_y(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        pagina = self.tienda(self.otra)
        self.assertContains(pagina, 'id="pedNombre"')
        self.assertContains(pagina, 'id="pedTelefono"')

    def test_al_salir_de_la_sesion_global_se_deja_de_reconocer(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        self.assertNotContains(self.tienda(), 'id="pedNombre"')
        self.client.post(reverse('comprador_salir'))
        pagina = self.tienda()
        self.assertContains(pagina, 'id="pedNombre"')
        self.assertContains(pagina, 'id="pedTelefono"')


class MiCuentaReconocidaTests(VinculadaBase):
    def test_mi_cuenta_y_mis_pedidos_abren_para_el_comprador_vinculado(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        cuenta = self.client.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        self.assertEqual(cuenta.status_code, 200)
        self.assertEqual(cuenta.context['cuenta'], self.cuenta)
        pedidos = self.client.get(reverse('tienda_mis_pedidos', args=[self.empresa.slug]))
        self.assertEqual(pedidos.status_code, 200)
        self.assertEqual(pedidos.context['cuenta'], self.cuenta)

    def test_mis_pedidos_muestra_solo_los_de_la_cuenta_vinculada(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        self.assertEqual(self.pedir().status_code, 201)  # el pedido sale a la cuenta vinculada
        propio = Venta.objects.get()
        self.assertEqual(propio.cuenta_cliente, self.cuenta)
        pedidos = self.client.get(reverse('tienda_mis_pedidos', args=[self.empresa.slug]))
        self.assertEqual([p.pk for p in pedidos.context['pedidos']], [propio.pk])

    def test_el_comprador_sin_vinculo_va_a_ingresar_en_mi_cuenta_y_mis_pedidos(self):
        self.entrar_global(self.comprador())
        for nombre in ('tienda_mi_cuenta', 'tienda_mis_pedidos'):
            with self.subTest(vista=nombre):
                respuesta = self.client.get(reverse(nombre, args=[self.empresa.slug]))
                self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]),
                                     fetch_redirect_response=False)

    def test_vinculado_a_la_tienda_x_va_a_ingresar_en_la_tienda_y(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        for nombre in ('tienda_mi_cuenta', 'tienda_mis_pedidos'):
            with self.subTest(vista=nombre):
                respuesta = self.client.get(reverse(nombre, args=[self.otra.slug]))
                self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.otra.slug]),
                                     fetch_redirect_response=False)

    def test_al_salir_de_la_sesion_global_mi_cuenta_deja_de_abrir(self):
        comprador = self.comprador()
        self.vincular(comprador)
        self.entrar_global(comprador)
        self.assertEqual(self.client.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug])).status_code, 200)
        self.client.post(reverse('comprador_salir'))
        respuesta = self.client.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]),
                             fetch_redirect_response=False)


class SesionDeTiendaIntactaTests(VinculadaBase):
    def test_con_la_sesion_de_la_tienda_todo_sigue_igual_y_sin_sesion_es_invitado(self):
        invitado = self.tienda()
        self.assertContains(invitado, 'id="pedNombre"')
        self.ingresar()
        con_sesion = self.tienda()
        self.assertNotContains(con_sesion, 'id="pedNombre"')
        self.assertEqual(self.client.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug])).status_code, 200)
        self.client.post(reverse('tienda_salir', args=[self.empresa.slug]))
        self.assertContains(self.tienda(), 'id="pedNombre"')
        self.assertEqual(self.client.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug])).status_code, 302)

    def test_la_sesion_de_la_tienda_a_no_abre_la_tienda_b(self):
        self.ingresar()
        self.assertContains(self.tienda(self.otra), 'id="pedNombre"')
