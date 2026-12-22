"""Tienda T3 (S2, S1): registro libre en la tienda con código al correo, y T4b (S4): consentimientos al registrarse."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import check_password
from django.core.cache import caches
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from empresas.testing import crear_empresa_con_dueno

from . import consentimientos
from .cuentas import crear_cuenta, dar_acceso_desde_caja
from .models import Cliente, ConsentimientoCliente, CuentaCliente

CLAVE = 'Clave-segura-123'
MSG_NO_CREADA = 'No pudimos crear la cuenta con esos datos. Si ya te registraste antes, ingresa con tu correo.'
MSG_TERMINOS = 'Debes aceptar los términos y la política de privacidad para crear tu cuenta.'


class RegistroBase(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, _ = crear_empresa_con_dueno('tienda-a')
        self.otra, _ = crear_empresa_con_dueno('tienda-b')
        self.enviados = []

        def falso(clave, destinatario, contexto):
            self.enviados.append((clave, destinatario, dict(contexto)))
            return True

        parche = mock.patch('clientes.verificacion.enviar_transaccional', side_effect=falso)
        parche.start()
        self.addCleanup(parche.stop)
        self.url = reverse('tienda_registro', args=[self.empresa.slug])
        self.url_verificar = reverse('tienda_registro_verificar', args=[self.empresa.slug])

    def datos(self, **extra):
        datos = {'nombre': 'Ana Pérez', 'telefono': '0991234567', 'email': 'ana@example.com', 'cedula': '',
                 'password': CLAVE, 'password2': CLAVE, 'acepta_terminos': 'on'}
        datos.update(extra)
        return {k: v for k, v in datos.items() if v is not None}

    def registrar(self, cliente=None, **extra):
        return (cliente or self.client).post(self.url, self.datos(**extra))

    def estado(self):
        return CuentaCliente.objects.count(), ConsentimientoCliente.objects.count(), len(self.enviados)

    def codigo(self):
        return self.enviados[-1][2]['codigo']

    def sesion_iniciada(self, cliente=None, empresa=None):
        return f'tienda_cliente_{(empresa or self.empresa).pk}' in (cliente or self.client).session


class FormularioDeRegistroTests(RegistroBase):
    def test_el_formulario_es_de_una_columna_con_la_cedula_opcional_y_casillas_vacias(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        for campo in ['nombre', 'telefono', 'email', 'cedula', 'password', 'password2', 'acepta_terminos',
                      'acepta_promociones']:
            self.assertContains(respuesta, f'name="{campo}"')
        self.assertContains(respuesta, 'Cédula (opcional)')
        self.assertNotContains(respuesta, 'checked')
        self.assertContains(respuesta, reverse('tienda_privacidad', args=[self.empresa.slug]))
        self.assertContains(respuesta, reverse('tienda_terminos', args=[self.empresa.slug]))

    def test_la_casilla_de_promociones_es_aparte_y_opcional(self):
        self.assertEqual(self.registrar().status_code, 302)  # sin marcarla basta con los términos
        self.assertEqual(list(ConsentimientoCliente.objects.values_list('finalidad', flat=True)),
                         ['terminos_privacidad'])

    def test_tienda_cerrada_o_inexistente_da_404(self):
        self.assertEqual(self.client.get(reverse('tienda_registro', args=['no-existe'])).status_code, 404)
        self.empresa.activa = False
        self.empresa.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.registrar().status_code, 404)
        self.assertEqual(self.estado(), (0, 0, 0))

    def test_datos_invalidos_vuelven_con_el_error_y_no_crean_nada(self):
        casos = {
            'sin términos': ({'acepta_terminos': None}, MSG_TERMINOS),
            'contraseña corta': ({'password': 'corta', 'password2': 'corta'},
                                 'La contraseña debe tener al menos 8 caracteres.'),
            'no coinciden': ({'password2': 'Otra-clave-123'}, 'Las contraseñas no coinciden.'),
            'correo inválido': ({'email': 'no-es-correo'}, 'Ingresa un correo válido.'),
            'sin nombre': ({'nombre': ''}, 'Este dato es obligatorio.'),
            'sin teléfono': ({'telefono': ''}, 'Este dato es obligatorio.'),
            'teléfono raro': ({'telefono': 'abc'}, 'El teléfono debe tener entre 7 y 15 dígitos.'),
            'cédula corta': ({'cedula': '12'}, 'Ingresa una cédula válida.'),
        }
        for nombre, (extra, mensaje) in casos.items():
            respuesta = self.registrar(**extra)
            self.assertEqual(respuesta.status_code, 200, nombre)
            self.assertContains(respuesta, mensaje)
            self.assertEqual(self.estado(), (0, 0, 0), nombre)

    def test_el_registro_tiene_limite_por_ip(self):
        codigos = {self.registrar(Client(), nombre='').status_code for _ in range(12)}
        self.assertIn(429, codigos)

    def test_quien_ya_tiene_sesion_va_a_la_tienda(self):
        self.registrar()
        self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': self.codigo()})
        self.assertRedirects(self.client.get(self.url), reverse('tienda_publica', args=[self.empresa.slug]),
                             fetch_redirect_response=False)


class RegistroConCodigoTests(RegistroBase):
    def test_el_registro_deja_la_cuenta_pendiente_manda_el_codigo_y_no_inicia_sesion(self):
        respuesta = self.registrar(cedula='0102030405')
        self.assertRedirects(respuesta, self.url_verificar, fetch_redirect_response=False)
        cuenta = CuentaCliente.objects.get(empresa=self.empresa)
        self.assertEqual((cuenta.nombre, cuenta.telefono, cuenta.email, cuenta.cedula, cuenta.origen),
                         ('Ana Pérez', '0991234567', 'ana@example.com', '0102030405', 'tienda'))
        self.assertEqual((cuenta.activa, cuenta.pendiente_verificacion), (False, True))
        self.assertTrue(check_password(CLAVE, cuenta.password))
        self.assertNotEqual(cuenta.password, CLAVE)
        self.assertFalse(self.sesion_iniciada())
        self.assertEqual([(e[0], e[1]) for e in self.enviados], [('verificacion_correo', 'ana@example.com')])
        self.assertEqual(len(self.codigo()), 6)

    def test_el_registro_guarda_el_consentimiento_de_terminos_con_version_y_ip(self):
        self.client.post(self.url, self.datos(), REMOTE_ADDR='203.0.113.9')
        fila = ConsentimientoCliente.objects.get()
        self.assertEqual((fila.finalidad, fila.version, fila.ip, fila.empresa),
                         ('terminos_privacidad', consentimientos.VERSION_TEXTOS, '203.0.113.9', self.empresa))

    def test_marcar_promociones_otorga_promociones_y_sorteos(self):
        self.registrar(acepta_promociones='on')
        cuenta = CuentaCliente.objects.get()
        for finalidad in ('terminos_privacidad', 'promociones', 'sorteos_ranking'):
            self.assertTrue(consentimientos.vigente(cuenta, finalidad), finalidad)

    def test_la_cedula_es_opcional(self):
        self.assertEqual(self.registrar(cedula='').status_code, 302)
        self.assertEqual(CuentaCliente.objects.get().cedula, '')

    def test_la_pagina_de_verificacion_pide_el_codigo(self):
        self.registrar()
        respuesta = self.client.get(self.url_verificar)
        self.assertContains(respuesta, 'ana@example.com')
        self.assertContains(respuesta, 'name="codigo"')

    def test_sin_registro_en_curso_la_verificacion_vuelve_al_formulario(self):
        self.assertRedirects(self.client.get(self.url_verificar), self.url, fetch_redirect_response=False)
        self.assertRedirects(self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': '123456'}),
                             self.url, fetch_redirect_response=False)

    def test_un_codigo_malo_no_activa_la_cuenta(self):
        self.registrar()
        respuesta = self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': '000000'}, follow=True)
        self.assertContains(respuesta, 'El código no es correcto o venció. Pide uno nuevo.')
        cuenta = CuentaCliente.objects.get()
        self.assertEqual((cuenta.activa, cuenta.pendiente_verificacion, cuenta.email_verificado_en),
                         (False, True, None))
        self.assertFalse(self.sesion_iniciada())

    def test_el_codigo_correcto_activa_verifica_e_inicia_sesion(self):
        self.registrar()
        respuesta = self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': self.codigo()},
                                     follow=True)
        self.assertRedirects(respuesta, reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        self.assertContains(respuesta, 'Tu cuenta quedó activa')
        cuenta = CuentaCliente.objects.get()
        self.assertEqual((cuenta.activa, cuenta.pendiente_verificacion), (True, False))
        self.assertIsNotNone(cuenta.email_verificado_en)
        self.assertTrue(self.sesion_iniciada())

    def test_con_5_intentos_malos_el_codigo_se_anula(self):
        self.registrar()
        bueno = self.codigo()
        for _ in range(5):
            self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': '000000'})
        self.client.post(self.url_verificar, {'accion': 'verificar', 'codigo': bueno})
        self.assertFalse(CuentaCliente.objects.get().activa)

    def test_reenviar_manda_un_codigo_nuevo_pero_no_en_el_mismo_minuto(self):
        self.registrar()
        self.client.post(self.url_verificar, {'accion': 'reenviar'})
        self.assertEqual(len(self.enviados), 1)  # recién enviado: espera
        CuentaCliente.objects.update(codigo_verificacion_vence=timezone.now() + timedelta(minutes=10))
        respuesta = self.client.post(self.url_verificar, {'accion': 'reenviar'}, follow=True)
        self.assertContains(respuesta, 'Te enviamos un código nuevo')
        self.assertEqual(len(self.enviados), 2)

    def test_la_cuenta_pendiente_no_puede_ingresar(self):
        self.registrar()
        respuesta = Client().post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                                  {'usuario': 'ana@example.com', 'password': CLAVE})
        self.assertContains(respuesta, 'Usuario o contraseña incorrectos.')

    def test_un_fallo_del_correo_deja_reintentar_desde_la_pagina_de_verificacion(self):
        with mock.patch('clientes.verificacion.enviar_transaccional', return_value=False):
            respuesta = self.client.post(self.url, self.datos(), follow=True)
        self.assertContains(respuesta, 'No pudimos enviar el código')
        self.assertTrue(CuentaCliente.objects.filter(pendiente_verificacion=True).exists())


class RegistroDuplicadosTests(RegistroBase):
    def existente(self, empresa=None, **extra):
        cuenta = crear_cuenta(empresa or self.empresa, 'Ya Existe', '0980000000', 'ana@example.com', CLAVE,
                              cedula=extra.pop('cedula', '0102030405'))
        return cuenta

    def test_correo_o_cedula_ya_usados_dan_un_mensaje_generico_con_enlace_a_ingresar(self):
        self.existente()
        for extra in ({'email': 'ANA@example.com', 'cedula': ''},
                      {'email': 'otra@example.com', 'cedula': '010-2030405'}):
            antes = self.estado()
            respuesta = self.registrar(Client(), **extra)
            self.assertEqual(respuesta.status_code, 200)
            self.assertContains(respuesta, MSG_NO_CREADA)
            self.assertContains(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]))
            self.assertNotContains(respuesta, 'ya existe')
            self.assertEqual(self.estado(), antes)

    def test_los_datos_de_otra_tienda_no_cuentan(self):
        self.existente(empresa=self.otra)
        self.assertEqual(self.registrar(cedula='0102030405').status_code, 302)
        self.assertEqual(CuentaCliente.objects.filter(empresa=self.empresa).count(), 1)

    def test_registrarse_otra_vez_con_un_registro_sin_verificar_lo_reemplaza(self):
        self.registrar()
        primero = self.client
        self.registrar(Client(), nombre='Ana Otra')
        self.assertEqual(CuentaCliente.objects.count(), 1)
        self.assertEqual(CuentaCliente.objects.get().nombre, 'Ana Otra')
        self.assertEqual(ConsentimientoCliente.objects.count(), 1)
        # el registro anterior ya no existe: su sesión vuelve al formulario
        respuesta = primero.post(self.url_verificar, {'accion': 'verificar', 'codigo': self.enviados[0][2]['codigo']})
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)

    def test_los_registros_sin_verificar_de_mas_de_un_dia_se_limpian(self):
        self.registrar()
        CuentaCliente.objects.update(creado_en=timezone.now() - timedelta(days=2))
        self.registrar(Client(), email='b@example.com')
        self.assertEqual(list(CuentaCliente.objects.values_list('email', flat=True)), ['b@example.com'])


class CuentasDeCajaIntactasTests(RegistroBase):
    def test_la_cuenta_de_caja_sigue_entrando_con_su_clave_temporal(self):
        cliente = Cliente.objects.create(nombre='Luis', ruc_cedula='0911111111')
        cuenta, codigo, _ = dar_acceso_desde_caja(self.empresa, cliente)
        self.assertEqual((cuenta.origen, cuenta.activa, cuenta.pendiente_verificacion), ('cajero', True, False))
        respuesta = self.client.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                                     {'usuario': '0911111111', 'password': codigo})
        self.assertRedirects(respuesta, reverse('tienda_activar', args=[self.empresa.slug]),
                             fetch_redirect_response=False)

    def test_un_registro_sin_verificar_con_esa_cedula_no_bloquea_el_alta_en_caja(self):
        self.registrar(cedula='0911111111')
        cliente = Cliente.objects.create(nombre='Luis', ruc_cedula='0911111111')
        cuenta, codigo, _ = dar_acceso_desde_caja(self.empresa, cliente)
        self.assertEqual((cuenta.origen, cuenta.activa, cuenta.nombre), ('cajero', True, 'Luis'))
        self.assertTrue(codigo)
        self.assertEqual(CuentaCliente.objects.filter(cedula='0911111111').count(), 1)


class EnlaceCrearCuentaTests(RegistroBase):
    def test_la_pagina_de_ingreso_ofrece_crear_cuenta(self):
        respuesta = self.client.get(reverse('tienda_ingresar', args=[self.empresa.slug]))
        self.assertContains(respuesta, 'Crear cuenta')
        self.assertContains(respuesta, self.url)
