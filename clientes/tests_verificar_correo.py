"""Referidos R0a (S6, S8): el cliente verifica su correo con un código de 6 dígitos que llega por correo.

El código vence en 30 minutos, se guarda cifrado, se anula con 5 intentos fallidos y un fallo del correo nunca
rompe la página. El correo es único por tienda y todo queda dentro de la empresa de la dirección.
"""
from datetime import timedelta
from unittest import mock

from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from empresas.testing import crear_empresa_con_dueno

from .cuentas import crear_cuenta
from .models import CuentaCliente

CLAVE = 'Clave-segura-123'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, _ = crear_empresa_con_dueno('verif-a')
        self.otra, _ = crear_empresa_con_dueno('verif-b')
        self.cuenta = crear_cuenta(self.empresa, 'Ana', '0991234567', '', CLAVE, cedula='0102030405')
        self.enviados = []

        def falso(clave, destinatario, contexto):
            if getattr(self, 'falla', False):
                return False
            self.enviados.append((clave, destinatario, dict(contexto)))
            return True

        parche = mock.patch('clientes.verificacion.enviar_transaccional', side_effect=falso)
        parche.start()
        self.addCleanup(parche.stop)
        self.url = reverse('tienda_mi_cuenta', args=[self.empresa.slug])
        self.client.post(reverse('tienda_ingresar', args=[self.empresa.slug]), {'usuario': '0102030405', 'password': CLAVE})

    def pedir_codigo(self, email='ana@example.com'):
        return self.client.post(self.url, {'accion': 'enviar_codigo', 'email': email}, follow=True)

    def verificar(self, codigo):
        return self.client.post(self.url, {'accion': 'verificar', 'codigo': codigo}, follow=True)

    def ultimo_codigo(self):
        return self.enviados[-1][2]['codigo']

    def recargar(self):
        return CuentaCliente.objects.get(pk=self.cuenta.pk)


class VerificarCorreoTests(Base):
    def test_pedir_codigo_guarda_el_correo_sin_verificar_y_envia_6_digitos(self):
        respuesta = self.pedir_codigo('Ana@Example.com')
        cuenta = self.recargar()
        self.assertEqual((cuenta.email, cuenta.email_verificado_en), ('ana@example.com', None))
        self.assertEqual(self.enviados[0][:2], ('verificacion_correo', 'ana@example.com'))
        self.assertRegex(self.ultimo_codigo(), r'^\d{6}$')
        self.assertContains(respuesta, 'Te enviamos un código a ana@example.com.')

    def test_el_codigo_correcto_verifica_el_correo(self):
        self.pedir_codigo()
        respuesta = self.verificar(self.ultimo_codigo())
        cuenta = self.recargar()
        self.assertIsNotNone(cuenta.email_verificado_en)
        self.assertEqual(cuenta.codigo_verificacion, '')
        self.assertContains(respuesta, 'Tu correo quedó verificado.')

    def test_codigo_incorrecto_vencido_o_tras_5_fallos_no_verifica(self):
        self.pedir_codigo()
        bueno = self.ultimo_codigo()
        self.assertContains(self.verificar('000000' if bueno != '000000' else '111111'),
                            'El código no es correcto o venció. Pide uno nuevo.')
        CuentaCliente.objects.filter(pk=self.cuenta.pk).update(codigo_verificacion_vence=timezone.now() - timedelta(seconds=1))
        self.verificar(bueno)
        self.assertIsNone(self.recargar().email_verificado_en)
        self.pedir_codigo()
        bueno = self.ultimo_codigo()
        for _ in range(5):
            self.verificar('999999' if bueno != '999999' else '888888')
        caches['ratelimit'].clear()
        self.verificar(bueno)
        self.assertIsNone(self.recargar().email_verificado_en)

    def test_el_codigo_se_guarda_cifrado(self):
        from django.db import connection
        self.pedir_codigo()
        with connection.cursor() as cursor:
            cursor.execute('SELECT codigo_verificacion FROM clientes_cuentacliente WHERE id = %s', [self.cuenta.pk])
            self.assertNotIn(self.ultimo_codigo(), cursor.fetchone()[0])

    def test_cambiar_el_correo_quita_la_verificacion(self):
        self.pedir_codigo()
        self.verificar(self.ultimo_codigo())
        self.pedir_codigo('nuevo@example.com')
        cuenta = self.recargar()
        self.assertEqual((cuenta.email, cuenta.email_verificado_en), ('nuevo@example.com', None))

    def test_un_correo_de_otra_cuenta_de_la_misma_tienda_se_rechaza(self):
        crear_cuenta(self.empresa, 'Luis', '', 'luis@example.com', CLAVE, cedula='1712345678')
        respuesta = self.pedir_codigo('LUIS@example.com')
        self.assertContains(respuesta, 'Ese correo ya lo usa otra cuenta de esta tienda.')
        self.assertEqual(self.recargar().email, '')
        self.assertEqual(self.enviados, [])

    def test_el_mismo_correo_en_otra_tienda_si_se_puede(self):
        crear_cuenta(self.otra, 'Ana', '', 'ana@example.com', CLAVE, cedula='0102030405')
        self.pedir_codigo()
        self.assertEqual(self.recargar().email, 'ana@example.com')

    def test_si_falla_el_correo_avisa_y_no_da_500(self):
        self.falla = True
        respuesta = self.pedir_codigo()
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'No pudimos enviar el código. Intenta de nuevo en unos minutos.')

    def test_correo_invalido_se_rechaza(self):
        respuesta = self.pedir_codigo('no-es-correo')
        self.assertContains(respuesta, 'Ingresa un correo válido.')
        self.assertEqual(self.enviados, [])


class AccesoTests(Base):
    def test_sin_sesion_de_esta_tienda_lleva_al_ingreso(self):
        self.client.post(reverse('tienda_salir', args=[self.empresa.slug]))
        respuesta = self.client.get(self.url)
        self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]), fetch_redirect_response=False)

    def test_la_sesion_de_otra_tienda_no_sirve(self):
        respuesta = self.client.get(reverse('tienda_mi_cuenta', args=[self.otra.slug]))
        self.assertEqual(respuesta.status_code, 302)


class EnlaceEnLaTiendaTests(Base):
    def test_la_cabecera_muestra_mi_cuenta_solo_con_sesion(self):
        tienda = reverse('tienda_publica', args=[self.empresa.slug])
        self.assertContains(self.client.get(tienda), f'href="{self.url}"')
        self.client.post(reverse('tienda_salir', args=[self.empresa.slug]))
        self.assertNotContains(self.client.get(tienda), f'href="{self.url}"')
