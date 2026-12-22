"""Referidos R1b (S5, S7, S8, S12): enlace, página de invitación, registro con verificación, alta en caja y aislamiento.

Todo se prueba por las URLs públicas de la tienda (`/tienda/<slug>/r/<código>/` y `/tienda/<slug>/invitacion/`) y por
Clientes → Nuevo cliente. La empresa sale SIEMPRE de la dirección de la tienda.
"""
from datetime import timedelta
from unittest import mock

from django.contrib.messages import get_messages
from django.core.cache import caches
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from clientes import verificacion
from clientes.models import Cliente, CuentaCliente
from cupones.models import Cupon

from . import servicio
from .models import Referido
from .tests_r1b import CLAVE, Base

MSG_YA_CLIENTE = 'Ya eres cliente de esta tienda: ingresa con tu cuenta.'


class BaseVistas(Base):
    def setUp(self):
        super().setUp()
        caches['ratelimit'].clear()
        self.programa(self.nivel(nombre='Verifica', evento='verificacion', cantidad=1), dias_liberacion=2)
        self.codigo = servicio.codigo_de(self.referidor)
        self.enviados = []

        def falso(clave, destinatario, contexto):
            if getattr(self, 'falla', None):
                raise self.falla if isinstance(self.falla, Exception) else RuntimeError('correo caído')
            if getattr(self, 'no_envia', False):
                return False
            self.enviados.append((clave, destinatario, dict(contexto)))
            return True

        parche = mock.patch('clientes.verificacion.enviar_transaccional', side_effect=falso)
        parche.start()
        self.addCleanup(parche.stop)
        self.url_enlace = reverse('referido_enlace', args=[self.empresa.slug, self.codigo])
        self.url_invitacion = reverse('referido_invitacion', args=[self.empresa.slug])

    def datos(self, **extra):
        datos = {'nombre': 'Nora Nueva', 'cedula': '0912345678', 'email': 'nora@example.com',
                 'telefono': '0987654321', 'password': CLAVE, 'password2': CLAVE, 'acepta_terminos': 'on'}
        datos.update(extra)
        return datos

    def entrar_por_enlace(self, cliente=None):
        cliente = cliente or self.client
        cliente.get(self.url_enlace)
        return cliente

    def registrar(self, cliente=None, **extra):
        cliente = self.entrar_por_enlace(cliente)
        return cliente.post(self.url_invitacion, self.datos(**extra))

    def mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def estado_db(self):
        return (CuentaCliente.objects.count(), Referido.objects.count(), len(self.enviados))

    def clave_sesion(self, empresa=None):
        return f'referido_{(empresa or self.empresa).pk}'


class EnlaceTests(BaseVistas):
    def test_el_enlace_guarda_el_codigo_en_la_sesion_y_lleva_a_la_invitacion(self):
        respuesta = self.client.get(self.url_enlace)
        self.assertRedirects(respuesta, self.url_invitacion, fetch_redirect_response=False)
        self.assertEqual(self.client.session[self.clave_sesion()], self.codigo)

    def test_el_enlace_tiene_limite_por_ip(self):
        codigos = {self.client.get(f'/tienda/{self.empresa.slug}/r/ZZZZZZZZ/').status_code for _ in range(65)}
        self.assertTrue(codigos & {403, 429}, codigos)

    def test_el_limite_del_enlace_tambien_cuenta_head(self):
        codigos = {self.client.head(f'/tienda/{self.empresa.slug}/r/ZZZZZZZZ/').status_code for _ in range(65)}
        self.assertTrue(codigos & {403, 429}, codigos)

    def test_el_enlace_solo_acepta_get_y_head(self):
        self.assertEqual(self.client.options(self.url_enlace).status_code, 405)
        self.assertEqual(self.client.post(self.url_enlace).status_code, 405)

    def test_el_enlace_acepta_minusculas(self):
        respuesta = self.client.get(reverse('referido_enlace', args=[self.empresa.slug, self.codigo.lower()]))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.client.session[self.clave_sesion()], self.codigo)

    def test_el_codigo_de_la_empresa_a_en_la_tienda_b_da_404_y_no_se_guarda(self):
        respuesta = self.client.get(reverse('referido_enlace', args=[self.otra.slug, self.codigo]))
        self.assertEqual(respuesta.status_code, 404)
        self.assertNotIn(self.clave_sesion(self.otra), self.client.session)
        self.assertNotIn(self.clave_sesion(), self.client.session)

    def test_un_codigo_inexistente_o_basura_da_404_sin_guardar_nada(self):
        for basura in ['ZZZZZZZZ', 'abc', 'x' * 300, '%00', "'%20OR%201=1", 'ñññññññ']:
            respuesta = self.client.get(f'/tienda/{self.empresa.slug}/r/{basura}/')
            self.assertEqual(respuesta.status_code, 404, basura)
        self.assertNotIn(self.clave_sesion(), self.client.session)

    def test_con_el_programa_pausado_el_enlace_da_404(self):
        from .configuracion import cambiar_estado
        cambiar_estado(self.empresa, 'pausar')
        self.assertEqual(self.client.get(self.url_enlace).status_code, 404)
        self.assertNotIn(self.clave_sesion(), self.client.session)

    def test_una_tienda_inexistente_o_cerrada_da_404(self):
        self.assertEqual(self.client.get(reverse('referido_enlace', args=['no-existe', self.codigo])).status_code, 404)

    def test_quien_ya_tiene_sesion_en_la_tienda_no_se_vuelve_referido(self):
        otro = self.cuenta('Ya cliente')
        self.client.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                         {'usuario': otro.cedula, 'password': CLAVE})
        respuesta = self.client.get(self.url_enlace)
        self.assertRedirects(respuesta, reverse('tienda_publica', args=[self.empresa.slug]),
                             fetch_redirect_response=False)
        self.assertEqual(self.mensajes(respuesta), [MSG_YA_CLIENTE])
        self.assertNotIn(self.clave_sesion(), self.client.session)


class InvitacionTests(BaseVistas):
    def test_sin_codigo_valido_en_la_sesion_la_invitacion_da_404(self):
        self.assertEqual(self.client.get(self.url_invitacion).status_code, 404)
        self.assertEqual(self.client.post(self.url_invitacion, self.datos()).status_code, 404)
        self.assertEqual(self.estado_db()[0], 1)  # solo el referidor

    def test_un_codigo_de_otra_empresa_en_la_sesion_no_sirve(self):
        sesion = self.client.session
        sesion[self.clave_sesion(self.otra)] = self.codigo
        sesion.save()
        self.assertEqual(self.client.get(reverse('referido_invitacion', args=[self.otra.slug])).status_code, 404)

    def test_si_el_programa_se_pausa_despues_la_invitacion_da_404(self):
        from .configuracion import cambiar_estado
        self.entrar_por_enlace()
        cambiar_estado(self.empresa, 'pausar')
        self.assertEqual(self.client.get(self.url_invitacion).status_code, 404)
        self.assertEqual(self.client.post(self.url_invitacion, self.datos()).status_code, 404)

    def test_la_pagina_muestra_el_formulario_y_el_nombre_de_quien_invita(self):
        self.entrar_por_enlace()
        respuesta = self.client.get(self.url_invitacion)
        self.assertContains(respuesta, 'Rita')
        self.assertNotContains(respuesta, 'Referidora')  # solo el primer nombre
        for campo in ['nombre', 'cedula', 'email', 'telefono', 'password', 'password2']:
            self.assertContains(respuesta, f'name="{campo}"')

    def test_el_registro_crea_la_cuenta_el_referido_la_sesion_y_manda_el_codigo(self):
        respuesta = self.registrar()
        self.assertRedirects(respuesta, reverse('tienda_mi_cuenta', args=[self.empresa.slug]),
                             fetch_redirect_response=False)
        cuenta = CuentaCliente.objects.get(empresa=self.empresa, cedula='0912345678')
        self.assertEqual((cuenta.nombre, cuenta.email, cuenta.telefono, cuenta.origen, cuenta.activa),
                         ('Nora Nueva', 'nora@example.com', '0987654321', 'tienda', True))
        self.assertTrue(cuenta.tiene_contrasena)
        self.assertIsNone(cuenta.email_verificado_en)
        referido = Referido.objects.get(referido=cuenta)
        self.assertEqual((referido.referidor, referido.origen, referido.estado, referido.empresa),
                         (self.referidor, 'invitacion', 'valido', self.empresa))
        self.assertEqual(len(referido.huella), 64)
        self.assertEqual(self.client.session[f'tienda_cliente_{self.empresa.pk}'], cuenta.pk)
        self.assertNotIn(self.clave_sesion(), self.client.session)
        self.assertEqual([(e[0], e[1]) for e in self.enviados], [('verificacion_correo', 'nora@example.com')])
        self.assertEqual(len(self.enviados[0][2]['codigo']), 6)
        self.assertEqual(self.auditoria('referido_registrado').count(), 1)

    def test_la_invitacion_pide_aceptar_terminos_y_guarda_el_consentimiento(self):
        antes = self.estado_db()
        respuesta = self.registrar(Client(), acepta_terminos='')
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Debes aceptar los términos y la política de privacidad para crear tu cuenta.')
        self.assertEqual(self.estado_db(), antes)
        self.registrar(Client(), acepta_promociones='on')
        cuenta = CuentaCliente.objects.get(cedula='0912345678')
        self.assertEqual(
            sorted(cuenta.consentimientos.values_list('finalidad', flat=True)),
            ['promociones', 'sorteos_ranking', 'terminos_privacidad'])

    def test_flujo_completo_enlace_registro_verificacion_liberacion_y_un_solo_premio(self):
        self.registrar()
        cuenta = CuentaCliente.objects.get(empresa=self.empresa, cedula='0912345678')
        url = reverse('tienda_mi_cuenta', args=[self.empresa.slug])
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(url, {'accion': 'verificar', 'codigo': self.enviados[-1][2]['codigo']},
                                         follow=True)
        self.assertContains(respuesta, 'Tu correo quedó verificado.')
        referido = Referido.objects.get(referido=cuenta)
        self.assertIsNotNone(referido.verificado_en)
        self.assertEqual(Cupon.objects.count(), 0)  # todavía dentro de los días de liberación
        self.assertEqual(servicio.evaluar(self.referidor), [])
        Referido.objects.filter(pk=referido.pk).update(verificado_en=timezone.now() - timedelta(days=3))
        emitidos = servicio.evaluar(self.referidor)
        self.assertEqual(len(emitidos), 1)
        self.assertEqual(emitidos[0].cuenta, self.referidor)
        self.assertEqual(emitidos[0].reglas['nivel']['nombre'], 'Verifica')
        servicio.evaluar(self.referidor)
        self.assertEqual(Cupon.objects.filter(origen='referido').count(), 1)

    def test_ya_registrados_se_rechazan_con_el_mismo_mensaje_y_sin_cambios(self):
        existente = self.cuenta('Ya existe')
        CuentaCliente.objects.filter(pk=existente.pk).update(telefono='0987654321')
        casos = {'cedula': existente.cedula, 'email': existente.email.upper(), 'telefono': '098 765-4321'}
        for campo, valor in casos.items():
            antes = self.estado_db()
            respuesta = self.registrar(Client(), **{campo: valor,
                                                    **({'cedula': '0911111111'} if campo != 'cedula' else {}),
                                                    **({'email': 'otra@example.com'} if campo != 'email' else {}),
                                                    **({'telefono': '0990000000'} if campo != 'telefono' else {})})
            self.assertEqual(respuesta.status_code, 200, campo)
            self.assertContains(respuesta, MSG_YA_CLIENTE)
            self.assertEqual(self.estado_db(), antes, campo)

    def test_los_datos_de_una_cuenta_de_otra_tienda_no_cuentan_como_ya_registrado(self):
        ajena = self.cuenta('En otra tienda', empresa=self.otra)
        respuesta = self.registrar(Client(), cedula=ajena.cedula, email=ajena.email, telefono=ajena.telefono)
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(CuentaCliente.objects.filter(empresa=self.empresa, cedula=ajena.cedula).exists())

    def test_el_auto_referido_se_rechaza_sin_cambios(self):
        for campo, valor in {'cedula': self.referidor.cedula, 'email': self.referidor.email,
                             'telefono': self.referidor.telefono}.items():
            antes = self.estado_db()
            respuesta = self.registrar(Client(), **{campo: valor})
            self.assertEqual(respuesta.status_code, 200, campo)
            # Mismo mensaje que "ya eres cliente": no confirma datos del referidor a quien tenga el enlace.
            self.assertContains(respuesta, MSG_YA_CLIENTE)
            self.assertNotContains(respuesta, 'No puedes referirte a ti mismo.')
            self.assertEqual(self.estado_db(), antes, campo)

    def test_pasarse_de_referidos_por_dia_deja_el_registro_en_revision_y_no_cuenta(self):
        self.programa(self.nivel(nombre='Verifica', evento='verificacion', cantidad=1), activar=False,
                      referidos_por_dia=1, dias_liberacion=0)
        self.registrar(Client(), cedula='0911111111', email='a@example.com', telefono='0981111111')
        self.registrar(Client(), cedula='0922222222', email='b@example.com', telefono='0982222222')
        estados = list(Referido.objects.order_by('pk').values_list('estado', flat=True))
        self.assertEqual(estados, ['valido', 'en_revision'])
        segundo = Referido.objects.get(estado='en_revision')
        Referido.objects.filter(pk__in=Referido.objects.values('pk')).update(verificado_en=timezone.now())
        self.assertEqual(len(servicio.evaluar(self.referidor)), 1)  # solo el válido cuenta (nivel de 1)
        segundo.refresh_from_db()
        self.assertEqual(segundo.motivo, 'Superó el límite de referidos por día.')

    def test_el_mismo_dispositivo_que_el_referidor_deja_el_registro_en_revision(self):
        referidor = Client()
        referidor.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                       {'usuario': self.referidor.cedula, 'password': CLAVE})
        referidor.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))  # aquí comparte su enlace
        self.assertEqual(len(CuentaCliente.objects.get(pk=self.referidor.pk).huella_dispositivo), 64)
        self.registrar(Client())  # mismo equipo y navegador (el cliente de pruebas)
        referido = Referido.objects.get()
        self.assertEqual((referido.estado, referido.motivo), ('en_revision', 'Mismo dispositivo que el referidor.'))

    def test_otro_dispositivo_no_se_marca(self):
        referidor = Client()
        referidor.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                       {'usuario': self.referidor.cedula, 'password': CLAVE})
        referidor.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        self.registrar(Client(HTTP_USER_AGENT='Otro navegador/1.0'))
        self.assertEqual(Referido.objects.get().estado, 'valido')

    def test_un_fallo_del_correo_no_rompe_el_registro(self):
        for falla in ('no_envia', 'excepcion'):
            self.no_envia, self.falla = falla == 'no_envia', (RuntimeError('caído') if falla == 'excepcion' else None)
            sufijo = '1' if falla == 'no_envia' else '2'
            nuevo = Client()
            respuesta = self.registrar(nuevo, cedula=f'091{sufijo}111111', email=f'f{sufijo}@example.com',
                                       telefono=f'098{sufijo}111111')
            self.assertEqual(respuesta.status_code, 302, falla)
            cuenta = CuentaCliente.objects.get(email=f'f{sufijo}@example.com')
            self.assertTrue(Referido.objects.filter(referido=cuenta).exists())
            seguida = nuevo.get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
            self.assertContains(seguida, f'f{sufijo}@example.com')  # ya entró y puede pedir otro código

    def test_datos_invalidos_vuelven_a_la_pagina_con_el_error_y_no_crean_nada(self):
        casos = [
            {'nombre': ''}, {'cedula': ''}, {'cedula': '12'}, {'cedula': '9999999999999'}, {'email': 'no-es-correo'},
            {'email': ''}, {'telefono': ''}, {'telefono': 'abc'}, {'password': 'corta', 'password2': 'corta'},
            {'password2': 'Otra-clave-123'}, {'nombre': 'N' * 5000}, {'email': 'e' * 400 + '@x.com'},
            {'cedula': '0' * 500}, {'nombre': 'Nul\x00o'}, {'telefono': '9' * 100},
        ]
        for caso in casos:
            caches['ratelimit'].clear()  # el límite por IP no es lo que se prueba aquí
            antes = self.estado_db()
            respuesta = self.registrar(Client(), **caso)
            self.assertEqual(respuesta.status_code, 200, caso)
            self.assertEqual(self.estado_db(), antes, caso)

    def test_campos_ausentes_o_extra_no_dan_error_500(self):
        cliente = self.entrar_por_enlace(Client())
        self.assertEqual(cliente.post(self.url_invitacion, {}).status_code, 200)
        self.assertEqual(cliente.post(self.url_invitacion, {'nombre': ['a', 'b'], 'zzz': '1'}).status_code, 200)
        self.assertEqual(cliente.put(self.url_invitacion).status_code, 405)

    def test_el_registro_tiene_limite_por_ip(self):
        cliente = self.entrar_por_enlace(Client())
        codigos = {cliente.post(self.url_invitacion, self.datos(nombre='')).status_code for _ in range(12)}
        self.assertTrue(codigos & {403, 429}, codigos)

    def test_la_invitacion_no_deja_a_quien_ya_tiene_sesion_registrarse_de_nuevo(self):
        self.registrar()
        respuesta = self.client.get(self.url_invitacion)
        self.assertEqual(respuesta.status_code, 404)  # el código de la sesión se gasta al registrarse
        self.assertEqual(Referido.objects.count(), 1)


class MiCuentaTests(BaseVistas):
    def ingresar(self):
        cliente = Client()
        cliente.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                     {'usuario': self.referidor.cedula, 'password': CLAVE})
        return cliente

    def test_mi_cuenta_muestra_el_enlace_para_compartir_y_el_boton_de_whatsapp(self):
        respuesta = self.ingresar().get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        enlace = f'http://testserver/tienda/{self.empresa.slug}/r/{self.codigo}/'
        self.assertContains(respuesta, enlace)
        self.assertContains(respuesta, 'https://wa.me/?text=')
        self.assertContains(respuesta, 'qrcode.min.js')

    def test_sin_programa_activo_no_hay_enlace(self):
        from .configuracion import cambiar_estado
        cambiar_estado(self.empresa, 'pausar')
        respuesta = self.ingresar().get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        self.assertNotContains(respuesta, f'/r/{self.codigo}/')
        self.assertNotContains(respuesta, 'wa.me')

    def test_el_codigo_de_un_cliente_nunca_aparece_en_la_tienda_de_otro(self):
        respuesta = self.ingresar().get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        self.assertNotContains(respuesta, self.otra.slug)

    def test_al_entrar_a_mi_cuenta_se_evalua_el_programa_del_referidor(self):
        referido = self.referir(verificado_hace_dias=5)
        self.assertEqual(referido.estado, 'valido')
        self.ingresar().get(reverse('tienda_mi_cuenta', args=[self.empresa.slug]))
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor, origen='referido').count(), 1)


class AltaEnCajaTests(BaseVistas):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.dueno)

    def crear(self, cedula='0955555552', **extra):
        datos = {'nombre': 'Carlos Caja', 'tipo_identificacion': 'cedula', 'ruc_cedula': cedula,
                 'email': '', 'telefono': '', 'direccion': '', 'notas': '', **extra}
        return self.client.post(reverse('crear_cliente'), datos, follow=True)

    def textos(self, respuesta):
        return [str(m) for m in respuesta.context['messages']]

    def test_el_codigo_del_referidor_vincula_a_la_cuenta_recien_creada(self):
        respuesta = self.crear(codigo_referido=self.codigo.lower())
        cuenta = CuentaCliente.objects.get(empresa=self.empresa, cedula='0955555552')
        referido = Referido.objects.get(referido=cuenta)
        self.assertEqual((referido.referidor, referido.origen, referido.estado, referido.huella),
                         (self.referidor, 'caja', 'valido', ''))
        self.assertIn('Cliente «Carlos Caja» referido por Rita.', ' '.join(self.textos(respuesta)))

    def test_sin_codigo_no_se_crea_referido(self):
        self.crear()
        self.assertEqual(Referido.objects.count(), 0)
        self.assertTrue(CuentaCliente.objects.filter(cedula='0955555552').exists())

    def test_una_cuenta_que_ya_existia_no_se_vincula(self):
        existente = self.cuenta('Ya tenia cuenta')
        respuesta = self.crear(cedula=existente.cedula, codigo_referido=self.codigo)
        self.assertEqual(Referido.objects.count(), 0)
        self.assertIn('Ese cliente ya tenía cuenta en la tienda: el código de referido no se aplicó.',
                      self.textos(respuesta))

    def test_un_codigo_invalido_no_impide_crear_al_cliente(self):
        for i, codigo in enumerate(['ZZZZZZZZ', 'basura!!', 'x' * 300]):
            respuesta = self.crear(cedula=('0900000001', '0900000019', '0900000027')[i], codigo_referido=codigo)
            self.assertIn('El código de referido no es válido en esta tienda.', self.textos(respuesta))
            self.assertTrue(CuentaCliente.objects.filter(cedula=('0900000001', '0900000019', '0900000027')[i]).exists())
        self.assertEqual(Referido.objects.count(), 0)

    def test_el_codigo_de_otra_empresa_no_vincula(self):
        ajena = self.cuenta('Ajena', empresa=self.otra)
        codigo = servicio.codigo_de(ajena)
        respuesta = self.crear(codigo_referido=codigo)
        self.assertIn('El código de referido no es válido en esta tienda.', self.textos(respuesta))
        self.assertEqual(Referido.objects.count(), 0)

    def test_con_el_programa_pausado_no_vincula(self):
        from .configuracion import cambiar_estado
        cambiar_estado(self.empresa, 'pausar')
        respuesta = self.crear(codigo_referido=self.codigo)
        self.assertEqual(Referido.objects.count(), 0)
        self.assertIn('El programa de referidos no está activo.', self.textos(respuesta))

    def test_la_pantalla_muestra_el_campo_solo_con_el_programa_activo(self):
        self.assertContains(self.client.get(reverse('crear_cliente')), 'name="codigo_referido"')
        from .configuracion import cambiar_estado
        cambiar_estado(self.empresa, 'pausar')
        self.assertNotContains(self.client.get(reverse('crear_cliente')), 'name="codigo_referido"')

    def test_el_referido_de_caja_cuenta_al_verificar_su_correo(self):
        self.crear(codigo_referido=self.codigo)
        cuenta = CuentaCliente.objects.get(cedula='0955555552')
        with mock.patch('clientes.verificacion.enviar_transaccional', return_value=True):
            verificacion.enviar_codigo(cuenta, 'carlos@example.com')
        cuenta.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(verificacion.verificar(cuenta, cuenta.codigo_verificacion))
        self.assertIsNotNone(Referido.objects.get(referido=cuenta).verificado_en)

    def test_crear_el_cliente_sigue_funcionando_como_antes(self):
        respuesta = self.crear(cedula='0926666660', nombre='Pedro Previo')
        self.assertTrue(Cliente.objects.filter(ruc_cedula='0926666660').exists())
        self.assertIn('Cliente "Pedro Previo" creado exitosamente.', self.textos(respuesta))
        self.assertEqual(Referido.objects.count(), 0)
