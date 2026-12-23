"""Referidos R2c (L14): el checkout de la tienda llama al enlace del mega sistema (`megasistema.enlace`).

Todo pasa por la vista pública `pedido_crear` y la página de la tienda. Un invitado sin cuenta global compra
exactamente igual que antes: mismas claves en la respuesta y mismos datos en el pedido.
"""
from decimal import Decimal
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.urls import reverse
from django.utils import timezone

from megasistema.models import Comprador, VinculoComprador

from .models import Venta
from .tests_checkout_tienda import Base


class EnlaceBase(Base):
    def comprador(self, email='ana@example.com', nombre='Ana Global'):
        return Comprador.objects.create(email=email, nombre=nombre, telefono='0991234567',
                                        password=make_password('Comprador-clave-123'), activo=True,
                                        verificado_en=timezone.now())

    def entrar_comprador(self, comprador):
        sesion = self.client.session
        sesion['comprador_id'] = comprador.pk
        sesion.save()

    def pagina(self):
        return self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))


class InvitadoSinCuentaGlobalTests(EnlaceBase):
    def test_un_invitado_compra_igual_que_hoy_mismas_claves_y_mismos_datos(self):
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 201)
        cuerpo = respuesta.json()
        venta = Venta.objects.get()
        self.assertEqual(sorted(cuerpo), ['estado', 'guardar_url', 'numero', 'ok', 'url'])
        self.assertEqual(cuerpo['guardar_url'], f"{reverse('tienda_registro', args=[self.empresa.slug])}?pedido={venta.token}")
        self.assertEqual((venta.nombre_cliente, venta.telefono_contacto), ('Ana Pérez', '0991234567'))
        self.assertIsNone(venta.cuenta_cliente)
        self.assertEqual((venta.descuento, venta.notas), (Decimal('0.00'), ''))
        self.assertFalse(Comprador.objects.exists() or VinculoComprador.objects.exists())

    def test_con_sesion_de_la_tienda_la_respuesta_tampoco_cambia(self):
        self.ingresar()
        cuerpo = self.pedir().json()
        self.assertEqual(sorted(cuerpo), ['estado', 'numero', 'ok', 'url'])
        self.assertEqual(Venta.objects.get().cuenta_cliente, self.cuenta)

    def test_si_el_enlace_falla_por_dentro_el_pedido_sale_igual(self):
        self.entrar_comprador(self.comprador())
        with mock.patch('megasistema.compradores.comprador_de_la_sesion', side_effect=RuntimeError('falla')):
            respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 201)
        self.assertEqual(sorted(respuesta.json()), ['estado', 'guardar_url', 'numero', 'ok', 'url'])
        self.assertEqual(Venta.objects.count(), 1)


class ConCuentaGlobalTests(EnlaceBase):
    def test_sin_marcar_la_casilla_el_pedido_sigue_como_invitado_y_no_se_crea_nada(self):
        self.entrar_comprador(self.comprador('nuevo@example.com'))
        cuerpo = self.pedir().json()
        self.assertEqual(sorted(cuerpo), ['estado', 'guardar_url', 'numero', 'ok', 'url'])
        self.assertIsNone(Venta.objects.get().cuenta_cliente)
        self.assertFalse(VinculoComprador.objects.exists())

    def test_con_la_casilla_marcada_se_crea_el_vinculo_y_el_pedido_queda_a_nombre_de_la_cuenta(self):
        comprador = self.comprador('nuevo@example.com', 'Nuevo Global')
        self.entrar_comprador(comprador)
        cuerpo = self.pedir(compartir_con_negocio='on').json()
        venta = Venta.objects.get()
        vinculo = VinculoComprador.objects.get(comprador=comprador)
        self.assertEqual(venta.cuenta_cliente, vinculo.cuenta)
        self.assertEqual(vinculo.cuenta.empresa, self.empresa)
        self.assertEqual(sorted(cuerpo), ['estado', 'numero', 'ok', 'url'])  # ya tiene cuenta: sin «Guardar mis datos»

    def test_si_el_negocio_ya_tiene_una_cuenta_con_ese_correo_se_ofrece_vincularla_con_sus_credenciales(self):
        self.entrar_comprador(self.comprador('ana@example.com'))  # la cuenta de la tienda de la base usa ese correo
        respuesta = self.pedir(compartir_con_negocio='on')
        self.assertEqual(respuesta.status_code, 201)
        cuerpo = respuesta.json()
        self.assertEqual(cuerpo['url_credenciales'], reverse('comprador_enlazar', args=[self.empresa.slug]))
        self.assertIn('guardar_url', cuerpo)
        self.assertIsNone(Venta.objects.get().cuenta_cliente)
        self.assertFalse(VinculoComprador.objects.exists())

    def test_el_negocio_sale_del_pedido_y_no_de_lo_que_mande_el_navegador(self):
        comprador = self.comprador('nuevo@example.com')
        self.entrar_comprador(comprador)
        self.pedir(compartir_con_negocio='on', empresa=self.otra.pk, slug=self.otra.slug)
        self.assertEqual(VinculoComprador.objects.get().empresa, self.empresa)

    def test_un_pedido_repetido_con_la_misma_clave_no_vuelve_a_enlazar_ni_a_pedir_credenciales(self):
        self.entrar_comprador(self.comprador('ana@example.com'))
        clave = '3f2b8c1e-5a4d-4e6f-9b7a-1c2d3e4f5a6b'
        self.pedir(compartir_con_negocio='on', clave_envio=clave)
        repetido = self.pedir(compartir_con_negocio='on', clave_envio=clave)
        self.assertEqual(repetido.status_code, 200)
        self.assertNotIn('url_credenciales', repetido.json())


class CasillaEnElCheckoutTests(EnlaceBase):
    def test_con_sesion_global_la_casilla_va_dentro_del_formulario_del_pedido(self):
        self.entrar_comprador(self.comprador('nuevo@example.com'))
        html = self.pagina().content.decode()
        inicio = html.index('id="orderForm"')
        fin = html.index('</form>', inicio)
        casilla = html.index('name="compartir_con_negocio"')
        self.assertTrue(inicio < casilla < fin)
        self.assertIn('Se compartirá tu nombre, correo y teléfono con', html)
        self.assertNotRegex(html, r'name="compartir_con_negocio"[^>]*checked')

    def test_un_invitado_sin_cuenta_global_no_ve_la_casilla(self):
        self.assertNotContains(self.pagina(), 'compartir_con_negocio')

    def test_el_pedido_recibido_tiene_lugar_para_el_enlace_de_credenciales(self):
        pagina = self.pagina()
        self.assertContains(pagina, 'id="doneCredenciales"')
        self.assertContains(pagina, 'url_credenciales')
