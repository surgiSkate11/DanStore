"""Mega sistema T8 / F6 (S11 de odd/tasks/mega-m1.md): cuenta única del comprador, con el registro global cerrado.

Todo se prueba por el cliente de pruebas (lo que recibe cada rol). El correo sale por el mismo camino real
(`empresas.correos.enviar_transaccional` → `enviar_correo_saas`), con la conexión SMTP cambiada por la de memoria
para leerlo en `mail.outbox`.
"""
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import check_password, is_password_usable, make_password
from django.core import mail
from django.core.cache import cache, caches
from django.core.mail import get_connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from clientes.models import Cliente, CuentaCliente

from . import activacion
from .consentimientos import VERSION_TEXTOS
from .models import AjustesMega, Comprador, ConsentimientoComprador
from .tests import BaseMega, CLAVE

LOCMEM = 'django.core.mail.backends.locmem.EmailBackend'
MSG_NEUTRO = 'Si el correo puede registrarse, te enviamos un código de 6 dígitos.'
MSG_TERMINOS = 'Debes aceptar los términos y la política de privacidad para crear tu cuenta.'
MSG_CODIGO = 'El código no es correcto o venció. Pide uno nuevo.'
MSG_INGRESO = 'Correo o contraseña incorrectos.'
MSG_ESPERA = 'Espera un minuto antes de pedir otro código.'
CLAVE_COMPRADOR = 'Comprador-clave-123'


class CompradorBase(BaseMega):
    """Registro de compradores ABIERTO para las pruebas de flujo (el cierre se prueba aparte)."""

    def setUp(self):
        cache.clear()
        caches['ratelimit'].clear()
        parche = mock.patch('empresas.mail_utils.get_connection', side_effect=lambda **kw: get_connection(LOCMEM))
        parche.start()
        self.addCleanup(parche.stop)

    def abrir_registro(self):
        resultado = activacion.cambiar_registro(self.superadmin, True, 'Prueba del flujo')
        self.assertTrue(resultado.ok, resultado.mensaje)

    def url(self, nombre):
        return reverse(nombre)

    def datos(self, **extra):
        datos = {'nombre': 'Ana Pérez', 'email': 'ana@example.com', 'telefono': '0991234567',
                 'password': CLAVE_COMPRADOR, 'password2': CLAVE_COMPRADOR, 'acepta_terminos': 'on'}
        datos.update(extra)
        return {k: v for k, v in datos.items() if v is not None}

    def registrar(self, cliente=None, **extra):
        return (cliente or self.client).post(self.url('comprador_registro'), self.datos(**extra))

    def codigo_enviado(self, posicion=-1):
        mensaje = mail.outbox[posicion]
        encontrado = re.search(r'\b(\d{6})\b', mensaje.subject + ' ' + mensaje.body)
        self.assertIsNotNone(encontrado, mensaje.subject)
        return encontrado.group(1)

    def verificar(self, codigo, cliente=None):
        return (cliente or self.client).post(self.url('comprador_verificar'), {'accion': 'verificar', 'codigo': codigo})

    def crear_activo(self, email='ana@example.com', nombre='Ana Pérez', password=CLAVE_COMPRADOR, telefono=''):
        return Comprador.objects.create(email=email, nombre=nombre, telefono=telefono, password=make_password(password),
                                        activo=True, verificado_en=timezone.now())

    def ingresar(self, email='ana@example.com', password=CLAVE_COMPRADOR, cliente=None):
        return (cliente or self.client).post(self.url('comprador_ingresar'), {'email': email, 'password': password})

    def textos(self, respuesta):
        """Los mensajes que agregó ESTA petición (los de las anteriores, aún sin mostrar, no cuentan)."""
        return [str(m) for m in respuesta.wsgi_request._messages._queued_messages]


# ── Interruptor: registro global cerrado por defecto ────────────────────────────────────────────────────────────

class InterruptorTests(CompradorBase):
    RUTAS_GET = ['comprador_registro', 'comprador_verificar', 'comprador_ingresar', 'comprador_cuenta']

    def test_nace_cerrado_y_las_rutas_viven_bajo_explorar_cuenta(self):
        self.assertFalse(AjustesMega.de().registro_abierto)
        self.assertFalse(AjustesMega.registro_comprador_abierto())
        self.assertEqual(reverse('comprador_cuenta'), '/explorar/cuenta/')
        self.assertEqual(reverse('comprador_registro'), '/explorar/cuenta/registro/')
        self.assertEqual(reverse('comprador_verificar'), '/explorar/cuenta/verificar/')
        self.assertEqual(reverse('comprador_ingresar'), '/explorar/cuenta/ingresar/')
        self.assertEqual(reverse('comprador_salir'), '/explorar/cuenta/salir/')
        self.assertEqual(reverse('explorar_terminos'), '/explorar/terminos/')
        self.assertEqual(reverse('explorar_privacidad'), '/explorar/privacidad/')

    def test_sin_fila_de_ajustes_tambien_esta_cerrado_y_mirar_no_escribe(self):
        AjustesMega.objects.all().delete()
        self.assertEqual(self.client.get(self.url('comprador_registro')).status_code, 404)
        self.assertFalse(AjustesMega.objects.exists())

    def test_cerrado_el_alta_de_cuentas_nuevas_da_404_a_todos_menos_al_superadmin(self):
        for usuario in (None, self.dueno, self.empleado):
            cliente = Client()
            if usuario:
                cliente.force_login(usuario)
            for nombre in ('comprador_registro', 'comprador_verificar'):
                self.assertEqual(cliente.get(reverse(nombre)).status_code, 404, (usuario, nombre))
                self.assertEqual(cliente.post(reverse(nombre), {'accion': 'reenviar'}).status_code, 404)

    def test_cerrado_el_resto_de_la_cuenta_no_es_404_para_quien_no_tiene_cuenta(self):
        # El interruptor cierra solo el alta: ingresar, los textos legales y salir siguen respondiendo.
        cliente = Client()
        self.assertEqual(cliente.get(self.url('comprador_ingresar')).status_code, 200)
        self.assertEqual(cliente.get(reverse('explorar_terminos')).status_code, 200)
        self.assertEqual(cliente.get(reverse('explorar_privacidad')).status_code, 200)
        self.assertEqual(cliente.post(reverse('comprador_salir')).status_code, 302)
        self.assertEqual(cliente.get(self.url('comprador_cuenta')).status_code, 302)  # sin sesión: al ingreso

    def test_cerrado_un_post_de_registro_no_crea_nada_ni_envia_correo(self):
        for usuario in (None, self.dueno):
            cliente = Client()
            if usuario:
                cliente.force_login(usuario)
            self.assertEqual(self.registrar(cliente=cliente).status_code, 404)
        self.assertEqual(Comprador.objects.count(), 0)
        self.assertEqual(ConsentimientoComprador.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_cerrado_un_comprador_que_ya_tiene_cuenta_si_puede_ingresar(self):
        comprador = self.crear_activo()
        respuesta = self.ingresar()
        self.assertRedirects(respuesta, self.url('comprador_cuenta'), fetch_redirect_response=False)
        self.assertEqual(self.client.session['comprador_id'], comprador.pk)

    def test_cerrado_la_pagina_de_ingreso_no_ofrece_crear_cuenta(self):
        html = self.client.get(self.url('comprador_ingresar')).content.decode()
        self.assertNotIn(reverse('comprador_registro'), html)
        self.abrir_registro()
        self.assertIn(reverse('comprador_registro'), self.client.get(self.url('comprador_ingresar')).content.decode())

    def test_cerrado_el_superadmin_si_puede_probarlo_con_aviso_de_vista_previa(self):
        self.entrar()
        for nombre in ('comprador_registro', 'comprador_ingresar', 'explorar_terminos', 'explorar_privacidad'):
            respuesta = self.client.get(reverse(nombre))
            self.assertEqual(respuesta.status_code, 200, nombre)
        self.assertContains(self.client.get(self.url('comprador_registro')), 'Vista previa')
        self.assertNotContains(self.client.get(self.url('comprador_ingresar')), 'Vista previa')
        self.assertContains(self.client.get(self.url('comprador_ingresar')), reverse('comprador_registro'))
        # Sin comprador con sesión, el perfil y la verificación lo mandan a donde corresponde (no es 404).
        self.assertEqual(self.client.get(self.url('comprador_cuenta')).status_code, 302)
        self.assertEqual(self.client.get(self.url('comprador_verificar')).status_code, 302)

    def test_cerrado_el_superadmin_puede_registrar_una_cuenta_de_prueba(self):
        self.entrar()
        self.assertEqual(self.registrar().status_code, 302)
        self.assertEqual(Comprador.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_abierto_el_publico_lo_ve_sin_aviso_de_vista_previa(self):
        self.abrir_registro()
        respuesta = self.client.get(self.url('comprador_registro'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Vista previa')

    def test_los_textos_legales_se_ven_siempre_aunque_el_registro_y_el_directorio_esten_cerrados(self):
        self.assertFalse(AjustesMega.registro_comprador_abierto() or AjustesMega.directorio_publico())
        for nombre in ('explorar_terminos', 'explorar_privacidad'):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)
            self.assertNotContains(self.client.get(reverse(nombre)), 'Vista previa')
        self.assertEqual(self.client.get(self.url('comprador_registro')).status_code, 404)

    def test_el_registro_no_se_abre_por_ningun_camino_ajeno_al_servicio(self):
        ajustes = AjustesMega.de()
        ajustes.registro_abierto = True
        with self.assertRaises(ValueError):
            ajustes.save()
        with self.assertRaises(ValueError):
            AjustesMega.objects.filter(pk=ajustes.pk).update(registro_abierto=True)
        with self.assertRaises(ValueError):
            AjustesMega.objects.bulk_update([ajustes], ['registro_abierto'])
        with self.assertRaises(ValueError):
            AjustesMega.objects.bulk_create([AjustesMega(pk=9, registro_abierto=True)])
        self.assertFalse(AjustesMega.registro_comprador_abierto())

    def test_el_registro_solo_se_abre_desde_su_pantalla_del_superadmin(self):
        # F8 agregó `mega_registro`; ninguna otra pantalla (p. ej. la del directorio) puede abrirlo.
        self.entrar()
        self.client.post(reverse('mega_directorio'), {'accion': 'abrir', 'motivo': 'x', 'registro_abierto': 'on'})
        self.assertFalse(AjustesMega.registro_comprador_abierto())

    def test_el_servicio_abre_con_motivo_deja_registro_y_no_toca_el_directorio(self):
        sin_motivo = activacion.cambiar_registro(self.superadmin, True, '  ')
        self.assertFalse(sin_motivo.ok)
        self.assertFalse(AjustesMega.registro_comprador_abierto())
        resultado = activacion.cambiar_registro(self.superadmin, True, 'Piloto con 2 amigos')
        self.assertTrue(resultado.ok)
        self.assertTrue(AjustesMega.registro_comprador_abierto())
        self.assertFalse(AjustesMega.directorio_publico())
        self.assertEqual(resultado.cambio.accion, 'abrir_registro')
        self.assertEqual(resultado.cambio.motivo, 'Piloto con 2 amigos')
        self.assertEqual(resultado.cambio.usuario_nombre, 'super')
        repetido = activacion.cambiar_registro(self.superadmin, True, 'otra vez')
        self.assertFalse(repetido.ok)
        cierre = activacion.cambiar_registro(self.superadmin, False, 'Se cierra')
        self.assertTrue(cierre.ok)
        self.assertFalse(AjustesMega.registro_comprador_abierto())
        self.assertEqual(cierre.cambio.accion, 'cerrar_registro')

    def test_el_historial_nombra_la_apertura_del_registro(self):
        activacion.cambiar_registro(self.superadmin, True, 'Piloto')
        self.entrar()
        self.assertContains(self.client.get(reverse('mega_historial')), 'Abrió el registro de compradores')


# ── Registro con código al correo ───────────────────────────────────────────────────────────────────────────────

class RegistroTests(CompradorBase):
    def setUp(self):
        super().setUp()
        self.abrir_registro()

    def test_la_casilla_de_terminos_existe_y_no_viene_premarcada(self):
        respuesta = self.client.get(self.url('comprador_registro'))
        html = respuesta.content.decode()
        casilla = re.search(r'<input[^>]*name="acepta_terminos"[^>]*>', html)
        self.assertIsNotNone(casilla)
        self.assertNotIn('checked', casilla.group(0))
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertContains(respuesta, reverse('explorar_terminos'))
        self.assertContains(respuesta, reverse('explorar_privacidad'))
        self.assertNotIn('cedula', html.lower())

    def test_despues_de_un_error_la_casilla_tampoco_vuelve_marcada(self):
        html = self.registrar(acepta_terminos=None).content.decode()
        self.assertNotIn('checked', re.search(r'<input[^>]*name="acepta_terminos"[^>]*>', html).group(0))

    def test_registro_feliz_deja_la_cuenta_inactiva_y_manda_el_codigo(self):
        respuesta = self.registrar(email='Ana@Example.COM')
        self.assertRedirects(respuesta, self.url('comprador_verificar'), fetch_redirect_response=False)
        comprador = Comprador.objects.get()
        self.assertEqual(comprador.email, 'ana@example.com')
        self.assertFalse(comprador.activo)
        self.assertIsNone(comprador.verificado_en)
        self.assertIsNone(comprador.eliminado_en)
        # La fila pendiente NO guarda lo que escribió quien se registró: nombre, teléfono y contraseña se guardan
        # recién al verificar el código, con los datos del navegador que lo verifica (ver los tests de pre-secuestro).
        self.assertEqual((comprador.nombre, comprador.telefono), ('', ''))
        self.assertFalse(is_password_usable(comprador.password))
        self.assertFalse(ConsentimientoComprador.objects.exists())
        self.assertEqual(self.textos(respuesta), [MSG_NEUTRO])
        self.assertNotIn('comprador_id', self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['ana@example.com'])
        self.assertRegex(mail.outbox[0].subject, r'\d{6}')
        # El código se guarda con hash: ni el código ni nada que lo delate queda en la fila.
        comprador.refresh_from_db()
        codigo = self.codigo_enviado()
        self.assertNotIn(codigo, comprador.codigo_hash)
        self.assertEqual(len(comprador.codigo_hash), 64)
        self.assertGreater(comprador.codigo_vence, timezone.now() + timedelta(minutes=29))
        self.assertLessEqual(comprador.codigo_vence, timezone.now() + timedelta(minutes=30))

    def test_con_el_codigo_correcto_la_cuenta_se_activa_y_entra(self):
        self.registrar()
        codigo = self.codigo_enviado()
        respuesta = self.verificar(codigo)
        self.assertRedirects(respuesta, self.url('comprador_cuenta'), fetch_redirect_response=False)
        comprador = Comprador.objects.get()
        self.assertTrue(comprador.activo)
        self.assertIsNotNone(comprador.verificado_en)
        self.assertEqual(comprador.codigo_hash, '')
        self.assertIsNone(comprador.codigo_vence)
        self.assertEqual(self.client.session['comprador_id'], comprador.pk)
        # Al verificar se guardan los datos de quien lo hizo.
        self.assertEqual((comprador.nombre, comprador.telefono), ('Ana Pérez', '0991234567'))
        self.assertTrue(check_password(CLAVE_COMPRADOR, comprador.password))

    def test_el_codigo_es_de_un_solo_uso(self):
        self.registrar()
        codigo = self.codigo_enviado()
        self.verificar(codigo)
        otro = Client()
        # Otro navegador que intentara reutilizarlo ni siquiera tiene un registro en curso.
        respuesta = self.verificar(codigo, cliente=otro)
        self.assertRedirects(respuesta, self.url('comprador_registro'), fetch_redirect_response=False)
        self.assertNotIn('comprador_id', otro.session)
        # Y en el mismo navegador, con el registro ya cerrado, tampoco sirve de nuevo.
        self.client.post(self.url('comprador_salir'))
        self.assertRedirects(self.verificar(codigo), self.url('comprador_registro'), fetch_redirect_response=False)
        self.assertNotIn('comprador_id', self.client.session)

    def test_codigo_incorrecto_no_activa_y_cuenta_el_intento(self):
        self.registrar()
        codigo = self.codigo_enviado()
        malo = '000000' if codigo != '000000' else '111111'
        respuesta = self.verificar(malo)
        self.assertRedirects(respuesta, self.url('comprador_verificar'), fetch_redirect_response=False)
        self.assertEqual(self.textos(respuesta), [MSG_CODIGO])
        comprador = Comprador.objects.get()
        self.assertFalse(comprador.activo)
        self.assertEqual(comprador.intentos_codigo, 1)
        self.assertNotIn('comprador_id', self.client.session)

    def test_codigo_con_letras_o_vacio_no_activa(self):
        self.registrar()
        for texto in ('', 'abcdef', '12 34'):
            self.verificar(texto)
        self.assertFalse(Comprador.objects.get().activo)

    def test_codigo_vencido_no_activa_aunque_sea_el_correcto(self):
        self.registrar()
        codigo = self.codigo_enviado()
        Comprador.objects.update(codigo_vence=timezone.now() - timedelta(seconds=1))
        respuesta = self.verificar(codigo)
        self.assertEqual(self.textos(respuesta), [MSG_CODIGO])
        self.assertFalse(Comprador.objects.get().activo)
        self.assertNotIn('comprador_id', self.client.session)

    def test_con_cinco_fallos_el_codigo_se_anula_aunque_luego_llegue_el_correcto(self):
        self.registrar()
        codigo = self.codigo_enviado()
        malo = '000000' if codigo != '000000' else '111111'
        for _ in range(5):
            self.verificar(malo)
        comprador = Comprador.objects.get()
        self.assertEqual(comprador.intentos_codigo, 5)
        self.assertEqual(comprador.codigo_hash, '')
        respuesta = self.verificar(codigo)
        self.assertEqual(self.textos(respuesta), [MSG_CODIGO])
        self.assertFalse(Comprador.objects.get().activo)

    def test_sin_registro_en_curso_la_verificacion_lleva_al_registro(self):
        self.crear_activo(email='otra@example.com')
        respuesta = self.verificar('123456')
        self.assertRedirects(respuesta, self.url('comprador_registro'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(self.url('comprador_verificar')).status_code, 302)

    def test_la_pagina_de_verificacion_muestra_el_formulario_del_codigo(self):
        self.registrar()
        respuesta = self.client.get(self.url('comprador_verificar'))
        self.assertContains(respuesta, 'name="codigo"')
        self.assertContains(respuesta, 'ana@example.com')

    def test_reenviar_espera_un_minuto_y_el_codigo_nuevo_reemplaza_al_anterior(self):
        with mock.patch('megasistema.codigos.secrets.randbelow', side_effect=[123456, 654321]):
            self.registrar()
            nuevo = self.client.post(self.url('comprador_verificar'), {'accion': 'reenviar'})
            self.assertEqual(self.textos(nuevo), [MSG_ESPERA])
            self.assertEqual(len(mail.outbox), 1)
            caches['ratelimit'].clear()  # pasó el minuto
            nuevo = self.client.post(self.url('comprador_verificar'), {'accion': 'reenviar'})
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(self.codigo_enviado(), '654321')
        self.assertEqual(self.codigo_enviado(0), '123456')
        self.verificar('123456')
        self.assertFalse(Comprador.objects.get().activo)
        self.verificar('654321')
        self.assertTrue(Comprador.objects.get().activo)

    def test_si_el_correo_falla_la_cuenta_queda_pendiente_y_no_hay_error(self):
        with mock.patch('empresas.mail_utils.get_connection', side_effect=OSError('sin red')):
            respuesta = self.registrar()
        self.assertRedirects(respuesta, self.url('comprador_verificar'), fetch_redirect_response=False)
        self.assertEqual(self.textos(respuesta), [MSG_NEUTRO])
        self.assertFalse(Comprador.objects.get().activo)

    def test_sin_marcar_la_casilla_no_se_crea_la_cuenta_ni_el_consentimiento_ni_el_correo(self):
        respuesta = self.registrar(acepta_terminos=None)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, MSG_TERMINOS)
        self.assertEqual(Comprador.objects.count(), 0)
        self.assertEqual(ConsentimientoComprador.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_el_consentimiento_queda_registrado_al_verificar_con_la_version_y_sin_ip(self):
        self.registrar()
        self.assertFalse(ConsentimientoComprador.objects.exists())  # aún nadie confirmó el correo
        self.verificar(self.codigo_enviado())
        consentimiento = ConsentimientoComprador.objects.get()
        self.assertEqual(consentimiento.comprador, Comprador.objects.get())
        self.assertEqual(consentimiento.finalidad, 'terminos_plataforma')
        self.assertEqual(consentimiento.version, VERSION_TEXTOS)
        self.assertIsNone(consentimiento.revocado_en)
        self.assertLess(timezone.now() - consentimiento.otorgado_en, timedelta(minutes=1))
        self.assertNotIn('ip', {f.name for f in ConsentimientoComprador._meta.get_fields()})

    def test_datos_invalidos_no_crean_nada(self):
        casos = [
            {'nombre': ''}, {'nombre': 'A'}, {'email': ''}, {'email': 'no-es-correo'}, {'email': 'ñandú@example.com'},
            {'password': 'corta1', 'password2': 'corta1'}, {'password2': 'otra-distinta-123'},
            {'password': '12345678', 'password2': '12345678'}, {'telefono': 'x' * 31}, {'nombre': 'N' * 121},
        ]
        for extra in casos:
            respuesta = self.registrar(**extra)
            self.assertEqual(respuesta.status_code, 200, extra)
        self.assertEqual(Comprador.objects.count(), 0)
        self.assertEqual(ConsentimientoComprador.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_el_telefono_es_opcional(self):
        self.assertEqual(self.registrar(telefono='').status_code, 302)
        self.assertEqual(Comprador.objects.get().telefono, '')

    def test_correo_duplicado_responde_igual_y_no_toca_la_cuenta_existente(self):
        existente = self.crear_activo(email='ana@example.com', nombre='Dueña Real')
        clave_antes = existente.password
        nuevo = self.registrar(email='nueva@example.com')
        enviados = len(mail.outbox)
        duplicado = self.registrar(cliente=Client(), email='ANA@example.com', nombre='Intrusa',
                                   password='Otra-clave-999', password2='Otra-clave-999')
        self.assertEqual((duplicado.status_code, duplicado['Location']), (nuevo.status_code, nuevo['Location']))
        self.assertEqual(self.textos(duplicado), self.textos(nuevo))
        self.assertEqual(Comprador.objects.filter(email='ana@example.com').count(), 1)
        existente.refresh_from_db()
        self.assertEqual((existente.nombre, existente.password), ('Dueña Real', clave_antes))
        self.assertEqual(ConsentimientoComprador.objects.filter(comprador=existente).count(), 0)
        self.assertEqual(len(mail.outbox), enviados)  # no manda código a un correo que ya tiene cuenta

    def test_correo_duplicado_no_se_puede_verificar_con_ningun_codigo(self):
        self.crear_activo(email='ana@example.com')
        otro = Client()
        self.registrar(cliente=otro, email='ana@example.com')
        for codigo in ('000000', '123456'):
            respuesta = self.verificar(codigo, cliente=otro)
            self.assertEqual(self.textos(respuesta), [MSG_CODIGO])
        self.assertNotIn('comprador_id', otro.session)

    def test_duplicado_con_cuenta_desactivada_o_eliminada_tampoco_se_revela_ni_se_pisa(self):
        desactivada = self.crear_activo(email='baja@example.com', nombre='Baja')
        Comprador.objects.filter(pk=desactivada.pk).update(activo=False)
        eliminada = self.crear_activo(email='borrada@example.com', nombre='Borrada')
        Comprador.objects.filter(pk=eliminada.pk).update(activo=False, eliminado_en=timezone.now())
        for correo in ('baja@example.com', 'borrada@example.com'):
            respuesta = self.registrar(cliente=Client(), email=correo, nombre='Intrusa')
            self.assertEqual(self.textos(respuesta), [MSG_NEUTRO])
        self.assertEqual(set(Comprador.objects.values_list('nombre', flat=True)), {'Baja', 'Borrada'})
        self.assertEqual(len(mail.outbox), 0)

    def test_registrarse_de_nuevo_con_un_correo_pendiente_reutiliza_la_misma_fila(self):
        self.registrar(nombre='Primero')
        caches['ratelimit'].clear()
        self.registrar(cliente=Client(), nombre='Segundo')
        self.assertEqual(Comprador.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(ConsentimientoComprador.objects.count(), 0)

    def test_registrar_de_nuevo_un_correo_pendiente_no_cambia_la_contrasena_de_quien_ya_pidio_codigo(self):
        # La víctima se registra y espera su código; un tercero registra el mismo correo con otra contraseña.
        victima, atacante = Client(), Client()
        self.registrar(cliente=victima, nombre='Víctima Real', password='Clave-de-la-victima-1',
                       password2='Clave-de-la-victima-1')
        caches['ratelimit'].clear()  # pasó el minuto: el segundo registro sí vuelve a mandar código
        respuesta = self.registrar(cliente=atacante, nombre='Atacante', password='Clave-del-atacante-1',
                                   password2='Clave-del-atacante-1')
        self.assertEqual(self.textos(respuesta), [MSG_NEUTRO])  # misma respuesta: no revela nada
        fila = Comprador.objects.get()
        self.assertFalse(is_password_usable(fila.password))  # ninguna contraseña quedó guardada en la fila pendiente
        self.assertEqual(fila.nombre, '')
        # El código llega al correo de la víctima; solo ella lo tiene y lo verifica con SU navegador.
        self.verificar(self.codigo_enviado(), cliente=victima)
        fila.refresh_from_db()
        self.assertTrue(fila.activo)
        self.assertEqual(fila.nombre, 'Víctima Real')
        self.assertTrue(check_password('Clave-de-la-victima-1', fila.password))
        self.assertFalse(check_password('Clave-del-atacante-1', fila.password))
        self.assertEqual(self.ingresar(email='ana@example.com', password='Clave-de-la-victima-1',
                                       cliente=Client()).status_code, 302)
        self.assertEqual(self.ingresar(email='ana@example.com', password='Clave-del-atacante-1',
                                       cliente=Client()).status_code, 200)

    def test_el_atacante_que_se_registro_primero_tampoco_se_queda_con_la_cuenta_de_la_victima(self):
        atacante, victima = Client(), Client()
        self.registrar(cliente=atacante, nombre='Atacante', password='Clave-del-atacante-1',
                       password2='Clave-del-atacante-1')
        caches['ratelimit'].clear()
        self.registrar(cliente=victima, nombre='Víctima Real', password='Clave-de-la-victima-1',
                       password2='Clave-de-la-victima-1')
        self.verificar(self.codigo_enviado(), cliente=victima)  # el código llegó al correo de la víctima
        fila = Comprador.objects.get()
        self.assertEqual(fila.nombre, 'Víctima Real')
        self.assertTrue(check_password('Clave-de-la-victima-1', fila.password))
        self.assertFalse(check_password('Clave-del-atacante-1', fila.password))
        self.assertNotIn('comprador_id', atacante.session)
        self.assertEqual(self.ingresar(email='ana@example.com', password='Clave-del-atacante-1',
                                       cliente=Client()).status_code, 200)

    def test_el_codigo_de_un_registro_solo_sirve_con_los_datos_del_navegador_que_lo_verifica(self):
        # Si el atacante consiguiera el código, activaría la cuenta con SUS datos, no con los de otro navegador.
        victima, otro = Client(), Client()
        self.registrar(cliente=victima, nombre='Víctima Real', password='Clave-de-la-victima-1',
                       password2='Clave-de-la-victima-1')
        caches['ratelimit'].clear()
        self.registrar(cliente=otro, nombre='Otro Navegador', password='Clave-de-otro-12345',
                       password2='Clave-de-otro-12345')
        self.verificar(self.codigo_enviado(), cliente=otro)
        fila = Comprador.objects.get()
        self.assertEqual(fila.nombre, 'Otro Navegador')
        self.assertTrue(check_password('Clave-de-otro-12345', fila.password))
        self.assertFalse(check_password('Clave-de-la-victima-1', fila.password))

    def test_un_registro_en_curso_con_el_formato_viejo_de_la_sesion_lleva_al_registro(self):
        sesion = self.client.session
        sesion['comprador_pendiente'] = 'ana@example.com'
        sesion.save()
        self.assertRedirects(self.client.get(self.url('comprador_verificar')), self.url('comprador_registro'),
                             fetch_redirect_response=False)

    def test_registro_repetido_en_el_mismo_minuto_no_manda_otro_correo_ni_reinicia_intentos(self):
        self.registrar()
        self.verificar('000000')
        self.registrar(cliente=Client())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Comprador.objects.get().intentos_codigo, 1)

    def test_correo_con_otra_capitalizacion_es_el_mismo_correo(self):
        self.registrar(email='MAYUS@example.com')
        self.assertEqual(Comprador.objects.get().email, 'mayus@example.com')

    def test_registro_con_sesion_de_comprador_lleva_a_la_cuenta(self):
        self.crear_activo()
        self.ingresar()
        self.assertRedirects(self.client.get(self.url('comprador_registro')), self.url('comprador_cuenta'),
                             fetch_redirect_response=False)

    def test_el_registro_exige_csrf_y_el_limite_por_ip(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post(
            self.url('comprador_registro'), self.datos()).status_code, 403)
        cliente = Client()
        estados = [cliente.post(self.url('comprador_registro'), self.datos(email=f'u{i}@example.com')).status_code
                   for i in range(11)]
        self.assertEqual(estados[:10], [302] * 10)
        self.assertEqual(estados[10], 429)

    def test_el_flujo_completo_no_crea_ni_toca_clientes_globales_ni_cuentas_de_tienda(self):
        clientes, cuentas = Cliente.objects.count(), CuentaCliente.objects.count()
        self.registrar()
        self.verificar(self.codigo_enviado())
        self.client.post(self.url('comprador_salir'))
        self.ingresar()
        self.client.post(self.url('comprador_cuenta'), {'nombre': 'Ana Nueva', 'telefono': '0990000000'})
        self.assertEqual((Cliente.objects.count(), CuentaCliente.objects.count()), (clientes, cuentas))


# ── Ingreso, salida y sesión separada ───────────────────────────────────────────────────────────────────────────

class IngresoTests(CompradorBase):
    def setUp(self):
        super().setUp()
        self.abrir_registro()

    def test_la_pagina_de_ingreso_es_un_formulario_post_con_csrf(self):
        html = self.client.get(self.url('comprador_ingresar')).content.decode()
        self.assertIn('method="post"', html)
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertIn('name="password"', html)

    def test_ingreso_correcto_abre_la_sesion_del_comprador_y_rota_la_clave(self):
        comprador = self.crear_activo(email='ana@example.com')
        sesion = self.client.session
        sesion['marca'] = 'se-conserva'
        sesion.save()
        antes = self.client.session.session_key
        respuesta = self.ingresar(email=' ANA@example.com ')
        self.assertRedirects(respuesta, self.url('comprador_cuenta'), fetch_redirect_response=False)
        self.assertEqual(self.client.session['comprador_id'], comprador.pk)
        self.assertNotEqual(self.client.session.session_key, antes)
        self.assertEqual(self.client.session['marca'], 'se-conserva')
        comprador.refresh_from_db()
        self.assertIsNotNone(comprador.ultimo_ingreso)

    def test_el_ingreso_no_usa_la_sesion_de_django_del_panel(self):
        self.crear_activo()
        self.ingresar()
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertIn(self.client.get(reverse('mega_lista')).status_code, (302, 403))

    def test_todos_los_fallos_dan_el_mismo_mensaje_generico(self):
        self.crear_activo(email='ana@example.com')
        desactivada = self.crear_activo(email='baja@example.com')
        Comprador.objects.filter(pk=desactivada.pk).update(activo=False)
        eliminada = self.crear_activo(email='borrada@example.com')
        Comprador.objects.filter(pk=eliminada.pk).update(activo=False, eliminado_en=timezone.now())
        pendiente = Comprador.objects.create(email='pendiente@example.com', nombre='P', password=make_password(CLAVE_COMPRADOR))
        casos = [('ana@example.com', 'clave-equivocada-1'), ('noexiste@example.com', CLAVE_COMPRADOR),
                 ('baja@example.com', CLAVE_COMPRADOR), ('borrada@example.com', CLAVE_COMPRADOR),
                 (pendiente.email, CLAVE_COMPRADOR)]
        for correo, clave in casos:
            respuesta = self.ingresar(email=correo, password=clave, cliente=Client())
            self.assertEqual(respuesta.status_code, 200, correo)
            self.assertContains(respuesta, MSG_INGRESO)
            self.assertNotIn('comprador_id', respuesta.wsgi_request.session)
            # El mensaje no dice si el correo existe, ni si la cuenta está pendiente, desactivada o eliminada.
            html = respuesta.content.decode().lower()
            for delator in ('no existe', 'pendiente', 'desactivad', 'eliminad', 'verific'):
                self.assertNotIn(delator, html, (correo, delator))
        for correo, clave in (('', ''), ('no-es-correo', 'x')):
            respuesta = self.ingresar(email=correo, password=clave, cliente=Client())
            self.assertEqual(respuesta.status_code, 200)
            self.assertNotIn('comprador_id', respuesta.wsgi_request.session)

    def test_el_ingreso_exige_csrf_y_tiene_limite_por_ip(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post(
            self.url('comprador_ingresar'), {'email': 'a@example.com', 'password': 'x'}).status_code, 403)
        cliente = Client()
        estados = [self.ingresar(email='a@example.com', password='x', cliente=cliente).status_code for _ in range(11)]
        self.assertEqual(estados[:10], [200] * 10)
        self.assertEqual(estados[10], 429)

    def test_salir_solo_por_post(self):
        self.crear_activo()
        self.ingresar()
        self.assertEqual(self.client.get(self.url('comprador_salir')).status_code, 405)
        self.assertIn('comprador_id', self.client.session)
        respuesta = self.client.post(self.url('comprador_salir'))
        self.assertRedirects(respuesta, self.url('comprador_ingresar'), fetch_redirect_response=False)
        self.assertNotIn('comprador_id', self.client.session)
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.url('comprador_salir')).status_code, 403)

    def test_la_pagina_de_la_cuenta_ofrece_salir_con_un_formulario_post(self):
        self.crear_activo()
        self.ingresar()
        html = self.client.get(self.url('comprador_cuenta')).content.decode()
        formulario = re.search(r'<form[^>]*action="%s"[^>]*>' % reverse('comprador_salir'), html)
        self.assertIsNotNone(formulario)
        self.assertIn('method="post"', formulario.group(0).lower())

    def test_comprador_id_no_pisa_la_sesion_de_la_tienda_ni_la_del_panel(self):
        comprador = self.crear_activo()
        sesion = self.client.session
        sesion[f'tienda_cliente_{self.empresa.pk}'] = 77
        sesion.save()
        self.client.force_login(self.dueno)
        panel = self.client.session['_auth_user_id']
        self.ingresar()
        sesion = self.client.session
        self.assertEqual(sesion[f'tienda_cliente_{self.empresa.pk}'], 77)
        self.assertEqual(sesion['_auth_user_id'], panel)
        self.assertEqual(sesion['comprador_id'], comprador.pk)
        self.client.post(self.url('comprador_salir'))
        sesion = self.client.session
        self.assertEqual(sesion[f'tienda_cliente_{self.empresa.pk}'], 77)
        self.assertEqual(sesion['_auth_user_id'], panel)
        self.assertNotIn('comprador_id', sesion)

    def test_la_sesion_del_panel_sigue_funcionando_con_comprador_dentro(self):
        self.crear_activo()
        self.ingresar()
        self.entrar()  # el superadmin entra al panel en el mismo navegador
        self.assertEqual(self.client.session['comprador_id'], Comprador.objects.get().pk)
        self.assertEqual(self.client.get(reverse('mega_lista')).status_code, 200)

    def test_la_sesion_de_la_tienda_y_su_salida_no_tocan_comprador_id(self):
        comprador = self.crear_activo()
        crear_cuenta(self.empresa, 'Ana Tienda', '0991111111', 'ana-tienda@example.com', 'Clave-tienda-123')
        self.ingresar()
        entrada = self.client.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                                   {'usuario': 'ana-tienda@example.com', 'password': 'Clave-tienda-123'})
        self.assertEqual(entrada.status_code, 302)
        sesion = self.client.session
        self.assertIn(f'tienda_cliente_{self.empresa.pk}', sesion)
        self.assertEqual(sesion['comprador_id'], comprador.pk)
        self.client.post(reverse('tienda_salir', args=[self.empresa.slug]))
        sesion = self.client.session
        self.assertNotIn(f'tienda_cliente_{self.empresa.pk}', sesion)
        self.assertEqual(sesion['comprador_id'], comprador.pk)

    def test_una_sesion_con_id_de_cuenta_inactiva_o_eliminada_no_vale_y_se_descarta(self):
        pendiente = Comprador.objects.create(email='p@example.com', nombre='P', password=make_password(CLAVE_COMPRADOR))
        eliminada = self.crear_activo(email='e@example.com')
        Comprador.objects.filter(pk=eliminada.pk).update(activo=False, eliminado_en=timezone.now())
        for comprador in (pendiente, eliminada, None):
            cliente = Client()
            sesion = cliente.session
            sesion['comprador_id'] = comprador.pk if comprador else 99999
            sesion.save()
            respuesta = cliente.get(self.url('comprador_cuenta'))
            self.assertRedirects(respuesta, self.url('comprador_ingresar'), fetch_redirect_response=False)
            self.assertNotIn('comprador_id', cliente.session)

    def test_ingresado_el_formulario_de_ingreso_lleva_a_la_cuenta(self):
        self.crear_activo()
        self.ingresar()
        self.assertRedirects(self.client.get(self.url('comprador_ingresar')), self.url('comprador_cuenta'),
                             fetch_redirect_response=False)


# ── Perfil y aislamiento entre compradores ──────────────────────────────────────────────────────────────────────

class PerfilTests(CompradorBase):
    def setUp(self):
        super().setUp()
        self.abrir_registro()
        self.a = self.crear_activo(email='a@example.com', nombre='Alicia Aguirre', telefono='0991111111')
        self.b = self.crear_activo(email='b@example.com', nombre='Beto Barrera', telefono='0992222222')
        self.cliente_a, self.cliente_b = Client(), Client()
        self.ingresar(email='a@example.com', cliente=self.cliente_a)
        self.ingresar(email='b@example.com', cliente=self.cliente_b)

    def test_sin_sesion_la_cuenta_lleva_al_ingreso(self):
        self.assertRedirects(Client().get(self.url('comprador_cuenta')), self.url('comprador_ingresar'),
                             fetch_redirect_response=False)

    def test_el_perfil_muestra_nombre_correo_y_telefono_del_propio_comprador(self):
        respuesta = self.cliente_a.get(self.url('comprador_cuenta'))
        self.assertContains(respuesta, 'Alicia Aguirre')
        self.assertContains(respuesta, 'a@example.com')
        self.assertContains(respuesta, '0991111111')
        self.assertTrue(respuesta.has_header('Cache-Control'))
        self.assertIn('no-store', respuesta['Cache-Control'])

    def test_el_comprador_a_no_ve_nada_del_comprador_b(self):
        html = self.cliente_a.get(self.url('comprador_cuenta')).content.decode()
        for dato in ('Beto Barrera', 'b@example.com', '0992222222'):
            self.assertNotIn(dato, html)
        html = self.cliente_b.get(self.url('comprador_cuenta')).content.decode()
        for dato in ('Alicia Aguirre', 'a@example.com', '0991111111'):
            self.assertNotIn(dato, html)

    def test_editar_el_perfil_cambia_solo_al_comprador_con_sesion(self):
        respuesta = self.cliente_a.post(self.url('comprador_cuenta'), {'nombre': 'Alicia Nueva', 'telefono': '0993333333'})
        self.assertRedirects(respuesta, self.url('comprador_cuenta'), fetch_redirect_response=False)
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual((self.a.nombre, self.a.telefono), ('Alicia Nueva', '0993333333'))
        self.assertEqual((self.b.nombre, self.b.telefono), ('Beto Barrera', '0992222222'))

    def test_campos_extra_enviados_a_mano_no_cambian_el_correo_ni_a_otro_comprador(self):
        self.cliente_a.post(self.url('comprador_cuenta'), {
            'nombre': 'Alicia Aguirre', 'telefono': '', 'email': 'robado@example.com', 'id': self.b.pk,
            'pk': self.b.pk, 'comprador_id': self.b.pk, 'activo': '', 'password': 'Hackeada-12345'})
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual(self.a.email, 'a@example.com')
        self.assertTrue(self.a.activo)
        self.assertTrue(check_password(CLAVE_COMPRADOR, self.a.password))
        self.assertEqual(self.a.telefono, '')  # el teléfono sí es editable y se puede dejar vacío
        self.assertEqual((self.b.nombre, self.b.email, self.b.telefono), ('Beto Barrera', 'b@example.com', '0992222222'))

    def test_un_nombre_vacio_no_se_guarda(self):
        respuesta = self.cliente_a.post(self.url('comprador_cuenta'), {'nombre': '  ', 'telefono': '0990000000'})
        self.assertEqual(respuesta.status_code, 200)
        self.a.refresh_from_db()
        self.assertEqual((self.a.nombre, self.a.telefono), ('Alicia Aguirre', '0991111111'))

    def test_el_perfil_exige_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        sesion = cliente.session
        sesion['comprador_id'] = self.a.pk
        sesion.save()
        self.assertEqual(cliente.post(self.url('comprador_cuenta'), {'nombre': 'X', 'telefono': ''}).status_code, 403)
        self.a.refresh_from_db()
        self.assertEqual(self.a.nombre, 'Alicia Aguirre')

    def test_la_sesion_de_una_tienda_o_del_panel_no_da_acceso_al_perfil(self):
        crear_cuenta(self.empresa, 'Ana Tienda', '0991111111', 'a@example.com', 'Clave-tienda-123')
        cliente = Client()
        cliente.force_login(self.dueno)
        cliente.post(reverse('tienda_ingresar', args=[self.empresa.slug]),
                     {'usuario': 'a@example.com', 'password': 'Clave-tienda-123'})
        self.assertRedirects(cliente.get(self.url('comprador_cuenta')), self.url('comprador_ingresar'),
                             fetch_redirect_response=False)


# ── Términos y privacidad de la plataforma ──────────────────────────────────────────────────────────────────────

class TextosLegalesTests(CompradorBase):
    def setUp(self):
        super().setUp()
        self.abrir_registro()

    def test_terminos_y_privacidad_son_paginas_propias_en_espanol_con_version(self):
        terminos = self.client.get(self.url('explorar_terminos'))
        privacidad = self.client.get(self.url('explorar_privacidad'))
        for respuesta in (terminos, privacidad):
            self.assertEqual(respuesta.status_code, 200)
            self.assertContains(respuesta, f'Versión {VERSION_TEXTOS}')
            self.assertContains(respuesta, '<html lang="es">')
        self.assertContains(terminos, 'Términos de uso')
        self.assertContains(privacidad, 'Política de privacidad')
        self.assertNotContains(terminos, 'Vista previa')

    def test_la_privacidad_dice_que_datos_se_guardan_y_que_no_se_pide_cedula(self):
        html = self.client.get(self.url('explorar_privacidad')).content.decode()
        for texto in ('nombre', 'correo', 'teléfono', 'contraseña', 'cédula'):
            self.assertIn(texto, html.lower())
        self.assertIn('no guardamos tu cédula', html.lower())
