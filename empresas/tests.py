import hashlib
import os
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from django.contrib.auth.models import User
from django.contrib import admin
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.db import DatabaseError
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from usuarios.models import UserProfile
from .middleware import TenantMiddleware, _obtener_session_timeout_minutos
from .models import (
	MAX_TAMANO_COMPROBANTE, ComprobantePagoSuscripcion, ConfiguracionSaaS, Empresa, MensajeTicket, Plan,
	SuscripcionEmpresa, Ticket,
)
from .testing import crear_empresa_con_dueno, plan_con_modulos


class SessionTimeoutTests(TestCase):
	def setUp(self):
		# Otras pruebas dejan el timeout de sesión cacheado.
		cache.clear()
		self.addCleanup(cache.clear)

	def test_timeout_global_se_aplica_a_usuario_de_empresa(self):
		empresa = Empresa.objects.create(nombre='Empresa A', slug='empresa-a')
		usuario = User.objects.create_user(username='owner_a', password='Correcta-123!')
		UserProfile.objects.create(user=usuario, empresa=empresa, rol='owner')
		ConfiguracionSaaS.objects.create(id=1, session_timeout=30)

		self.assertEqual(_obtener_session_timeout_minutos(), 30)

		request = RequestFactory().get('/dashboard/')
		request.user = usuario
		request.session = SessionStore()
		TenantMiddleware(lambda request: None).process_request(request)

		self.assertEqual(request.session.get_expiry_age(), 30 * 60)


class SuspensionMiddlewareTests(TestCase):
	def setUp(self):
		self.empresa = Empresa.objects.create(nombre='Vencida', slug='vencida')
		SuscripcionEmpresa.objects.create(
			empresa=self.empresa,
			fecha_vencimiento=timezone.now() - timedelta(days=1),
		)
		self.usuario = User.objects.create_user(username='owner_vencida', password='Correcta-123!')
		UserProfile.objects.create(user=self.usuario, empresa=self.empresa, rol='owner')
		self.client.force_login(self.usuario)

	def test_cuenta_vencida_es_redirigida_a_cuenta_suspendida(self):
		respuesta = self.client.get('/productos/')
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)

	def test_cuenta_vencida_sigue_bloqueada_si_falla_la_duracion_de_sesion(self):
		with mock.patch(
			'empresas.middleware._obtener_session_timeout_minutos',
			side_effect=DatabaseError('bd caida'),
		), self.assertLogs('empresas.middleware', level='ERROR'):
			respuesta = self.client.get('/productos/')
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)

	def test_error_inesperado_al_leer_el_perfil_no_se_esconde(self):
		request = RequestFactory().get('/productos/')
		request.user = self.usuario
		request.session = SessionStore()
		with mock.patch.object(UserProfile.objects, 'select_related', side_effect=RuntimeError('fallo')):
			with self.assertRaises(RuntimeError):
				TenantMiddleware(lambda request: None).process_request(request)

	def test_empresa_desactivada_es_redirigida_aunque_la_suscripcion_este_al_dia(self):
		self.empresa.suscripcion.fecha_vencimiento = timezone.now() + timedelta(days=30)
		self.empresa.suscripcion.save()
		self.empresa.activa = False
		self.empresa.save()
		respuesta = self.client.get('/productos/')
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)

	def test_cuenta_al_dia_no_es_redirigida(self):
		self.empresa.suscripcion.fecha_vencimiento = timezone.now() + timedelta(days=30)
		self.empresa.suscripcion.save()
		request = RequestFactory().get('/productos/')
		request.user = self.usuario
		request.session = SessionStore()
		self.assertIsNone(TenantMiddleware(lambda request: None).process_request(request))
		self.assertEqual(request.empresa, self.empresa)


class SuscripcionEmpresaTests(TestCase):
	def setUp(self):
		self.empresa = Empresa.objects.create(nombre='Empresa suscrita', slug='empresa-suscrita')

	def test_dias_restantes_no_redondea_a_cero_una_fecha_futura(self):
		suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa,
			fecha_inicio=timezone.now() - timedelta(days=30),
			fecha_vencimiento=timezone.now() + timedelta(hours=1),
		)

		self.assertEqual(suscripcion.dias_restantes(), 1)
		# Con 1 h restante ya está dentro de la ventana de 7 días (S3).
		self.assertTrue(suscripcion.puede_renovarse)

	def test_suscripcion_vencida_muestra_cien_por_ciento(self):
		suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa,
			fecha_inicio=timezone.now() - timedelta(days=31),
			fecha_vencimiento=timezone.now() - timedelta(seconds=1),
		)

		self.assertEqual(suscripcion.porcentaje_consumido(), 100)
		self.assertTrue(suscripcion.puede_renovarse)

# Create your tests here.


class PorcentajeConsumidoTests(TestCase):
	"""S1: la barra se calcula con segundos y marca 100 % al vencer."""

	def setUp(self):
		self.empresa = Empresa.objects.create(nombre='Barra', slug='barra')
		self.inicio = timezone.now().replace(microsecond=0)
		self.vencimiento = self.inicio + timedelta(days=30)
		self.suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa,
			fecha_inicio=self.inicio,
			fecha_vencimiento=self.vencimiento,
		)

	def _porcentaje_en(self, ahora):
		with mock.patch('empresas.models.timezone.now', return_value=ahora):
			return self.suscripcion.porcentaje_consumido()

	def test_ultima_hora_antes_de_vencer_marca_99_o_mas(self):
		porcentaje = self._porcentaje_en(self.vencimiento - timedelta(hours=1))
		self.assertGreaterEqual(porcentaje, 99)
		self.assertLess(porcentaje, 100)

	def test_ultimo_segundo_antes_de_vencer_no_llega_a_100_antes_de_tiempo(self):
		self.assertEqual(self._porcentaje_en(self.vencimiento - timedelta(seconds=1)), 99)

	def test_mitad_del_periodo_marca_50(self):
		self.assertEqual(self._porcentaje_en(self.inicio + timedelta(days=15)), 50)

	def test_un_dia_y_medio_consumido_usa_segundos_no_dias_enteros(self):
		# 36 h de 720 h = 5 %; con días truncados serían 1/30 = 3 %.
		self.assertEqual(self._porcentaje_en(self.inicio + timedelta(hours=36)), 5)

	def test_al_iniciar_marca_0(self):
		self.assertEqual(self._porcentaje_en(self.inicio), 0)

	def test_vencida_marca_100(self):
		self.assertEqual(self._porcentaje_en(self.vencimiento), 100)
		self.assertEqual(self._porcentaje_en(self.vencimiento + timedelta(days=5)), 100)

	def test_quedando_cero_dias_marca_100(self):
		with mock.patch('empresas.models.timezone.now', return_value=self.vencimiento):
			self.assertEqual(self.suscripcion.dias_restantes(), 0)
			self.assertEqual(self.suscripcion.porcentaje_consumido(), 100)

	def test_periodo_sin_duracion_marca_100(self):
		self.suscripcion.fecha_vencimiento = self.inicio
		self.assertEqual(self._porcentaje_en(self.inicio - timedelta(hours=1)), 100)

	def test_color_de_la_barra_sigue_los_umbrales(self):
		with mock.patch('empresas.models.timezone.now', return_value=self.vencimiento - timedelta(hours=1)):
			self.assertEqual(self.suscripcion.estado_color(), 'danger')
		with mock.patch('empresas.models.timezone.now', return_value=self.inicio + timedelta(days=15)):
			self.assertEqual(self.suscripcion.estado_color(), 'success')


class VentanaRenovacionTests(TestCase):
	"""S3: una sola regla `puede_renovarse` (vencida o a 7 días o menos de vencer)."""

	def setUp(self):
		self.empresa = Empresa.objects.create(nombre='Ventana', slug='ventana')
		self.ahora = timezone.now().replace(microsecond=0)
		self.plan = Plan.objects.create(nombre='Basico')

	def _suscripcion(self, vence_en, tipo_plan='mensual'):
		return SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan=tipo_plan,
			fecha_inicio=self.ahora - timedelta(days=23),
			fecha_vencimiento=self.ahora + vence_en,
		)

	def _puede(self, suscripcion):
		with mock.patch('empresas.models.timezone.now', return_value=self.ahora):
			return suscripcion.puede_renovarse

	def test_faltando_8_dias_no_se_puede_renovar(self):
		self.assertFalse(self._puede(self._suscripcion(timedelta(days=8))))

	def test_faltando_mas_de_7_dias_por_un_segundo_no_se_puede_renovar(self):
		self.assertFalse(self._puede(self._suscripcion(timedelta(days=7, seconds=1))))

	def test_faltando_exactamente_7_dias_se_puede_renovar(self):
		self.assertTrue(self._puede(self._suscripcion(timedelta(days=7))))

	def test_faltando_3_dias_se_puede_renovar(self):
		self.assertTrue(self._puede(self._suscripcion(timedelta(days=3))))

	def test_vencida_se_puede_renovar(self):
		suscripcion = self._suscripcion(-timedelta(seconds=1))
		self.assertTrue(self._puede(suscripcion))
		suscripcion.fecha_vencimiento = self.ahora - timedelta(days=40)
		self.assertTrue(self._puede(suscripcion))

	def test_renovar_vigente_suma_el_periodo_desde_el_vencimiento_sin_tocar_el_inicio(self):
		from datetime import datetime, timezone as tz
		vencimiento = datetime(2027, 3, 10, 15, 30, tzinfo=tz.utc)
		inicio = datetime(2027, 2, 10, 15, 30, tzinfo=tz.utc)
		ahora = vencimiento - timedelta(days=3)
		suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=inicio, fecha_vencimiento=vencimiento,
		)
		with mock.patch('empresas.models.timezone.now', return_value=ahora):
			estaba_vencida = suscripcion.renovar()
		suscripcion.refresh_from_db()
		self.assertFalse(estaba_vencida)
		self.assertEqual(suscripcion.fecha_vencimiento, datetime(2027, 4, 10, 15, 30, tzinfo=tz.utc))
		self.assertEqual(suscripcion.fecha_inicio, inicio)


class BloqueoPorVencimientoTests(TestCase):
	"""S4: se bloquea solo cuando fecha_vencimiento <= ahora."""

	def _usuario_con_vencimiento(self, delta):
		empresa = Empresa.objects.create(nombre='Bloqueo', slug='bloqueo')
		SuscripcionEmpresa.objects.create(
			empresa=empresa, plan=plan_con_modulos('productos'), fecha_vencimiento=timezone.now() + delta)
		usuario = User.objects.create_user(username='owner_bloqueo', password='Correcta-123!')
		UserProfile.objects.create(user=usuario, empresa=empresa, rol='owner')
		self.client.force_login(usuario)
		return empresa

	def test_con_una_hora_restante_conserva_el_acceso(self):
		self._usuario_con_vencimiento(timedelta(hours=1))
		respuesta = self.client.get('/productos/')
		self.assertNotEqual(respuesta.status_code, 302, respuesta.get('Location'))
		self.assertEqual(respuesta.status_code, 200)

	def test_vencida_hace_un_segundo_es_redirigida_a_cuenta_suspendida(self):
		self._usuario_con_vencimiento(-timedelta(seconds=1))
		respuesta = self.client.get('/productos/')
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)

	def test_acceso_activo_de_la_empresa_sigue_la_misma_regla(self):
		empresa = self._usuario_con_vencimiento(timedelta(hours=1))
		self.assertTrue(empresa.acceso_activo)
		SuscripcionEmpresa.objects.filter(empresa=empresa).update(
			fecha_vencimiento=timezone.now() - timedelta(seconds=1))
		empresa = Empresa.objects.get(pk=empresa.pk)
		self.assertFalse(empresa.acceso_activo)


class AccionAdminRenovarTests(TestCase):
	"""S3: la acción del admin de Django usa la misma regla que la vista y el modelo."""

	def setUp(self):
		self.empresa = Empresa.objects.create(nombre='Admin', slug='admin-renueva')
		self.plan = Plan.objects.create(nombre='Basico')
		self.suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=timezone.now() - timedelta(days=20),
			fecha_vencimiento=timezone.now() + timedelta(days=10),
		)
		self.superadmin = User.objects.create_superuser('super_admin', 'a@example.com', 'Clave-prueba-123')

	def _ejecutar_accion(self):
		"""Ejecuta la acción del admin directamente (el sitio admin exige OTP)."""
		modelo_admin = admin.site._registry[SuscripcionEmpresa]
		request = RequestFactory().post('/')
		request.user = self.superadmin
		mensajes = []
		with mock.patch.object(
			modelo_admin, 'message_user',
			side_effect=lambda req, texto, level=None: mensajes.append(str(texto)),
		):
			modelo_admin.renovar_suscripciones(
				request, SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk))
		return mensajes

	def _vencimiento(self):
		return SuscripcionEmpresa.objects.get(pk=self.suscripcion.pk).fecha_vencimiento

	def test_fuera_de_la_ventana_no_renueva(self):
		antes = self._vencimiento()
		textos = self._ejecutar_accion()
		self.assertEqual(self._vencimiento(), antes)
		self.assertTrue(any('7 días' in t and 'no puede renovarse' in t for t in textos), textos)

	def test_dentro_de_la_ventana_renueva_desde_el_vencimiento(self):
		SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).update(
			fecha_vencimiento=timezone.now() + timedelta(days=3))
		antes = self._vencimiento()
		self._ejecutar_accion()
		self.assertGreaterEqual(self._vencimiento(), antes + timedelta(days=28))



class PagoExitosoNoRenuevaTests(TestCase):
	"""T7 (L12/L13): abrir `pago_exitoso` no verifica ningún pago, así que no puede renovar."""

	def setUp(self):
		from .testing import crear_empresa_con_dueno
		self.empresa, self.dueno = crear_empresa_con_dueno('pago-exitoso', suscripcion=False)
		self.plan = Plan.objects.create(nombre='Pro')
		self.client.force_login(self.dueno)

	def _suscripcion(self, vence_en):
		ahora = timezone.now().replace(microsecond=0)
		return SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=ahora - timedelta(days=5), fecha_vencimiento=ahora + vence_en,
		)

	def _url(self, plan_id=None, tipo_plan='anual'):
		return reverse('pago_exitoso', args=[plan_id or self.plan.id, tipo_plan])

	def _estado(self):
		suscripcion = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.empresa.refresh_from_db()
		return (suscripcion.fecha_inicio, suscripcion.fecha_vencimiento, suscripcion.plan_id,
				suscripcion.tipo_plan, self.empresa.activa)

	def test_suscripcion_vigente_no_cambia_y_redirige_al_dashboard(self):
		self._suscripcion(timedelta(days=25))
		antes = self._estado()
		respuesta = self.client.get(self._url(), follow=False)
		self.assertRedirects(respuesta, reverse('dashboard_router'), fetch_redirect_response=False)
		self.assertEqual(self._estado(), antes)

	def test_suscripcion_vigente_con_otro_plan_y_tipo_no_cambia_plan_ni_tipo(self):
		self._suscripcion(timedelta(days=25))
		otro = Plan.objects.create(nombre='Premium')
		antes = self._estado()
		self.client.get(self._url(plan_id=otro.id, tipo_plan='anual'))
		self.assertEqual(self._estado(), antes)

	def test_suscripcion_vencida_sigue_bloqueada(self):
		self._suscripcion(-timedelta(days=2))
		antes = self._estado()
		respuesta = self.client.get(self._url())
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
		self.assertEqual(self._estado(), antes)
		protegida = self.client.get('/productos/')
		self.assertRedirects(protegida, reverse('cuenta_suspendida'), fetch_redirect_response=False)

	def test_empresa_desactivada_sigue_desactivada(self):
		self._suscripcion(timedelta(days=25))
		Empresa.objects.filter(pk=self.empresa.pk).update(activa=False)
		antes = self._estado()
		respuesta = self.client.get(self._url())
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
		self.assertEqual(self._estado(), antes)
		self.assertFalse(self._estado()[4])

	def test_sin_suscripcion_no_crea_ninguna(self):
		respuesta = self.client.get(self._url())
		self.assertEqual(respuesta.status_code, 302)
		self.assertFalse(SuscripcionEmpresa.objects.filter(empresa=self.empresa).exists())

	def test_muestra_mensaje_de_pago_recibido_en_espanol(self):
		self._suscripcion(timedelta(days=25))
		respuesta = self.client.get(self._url())
		textos = [str(m) for m in respuesta.wsgi_request._messages]
		self.assertEqual(len(textos), 1, textos)
		self.assertIn('Recibimos tu pago', textos[0])
		self.assertIn('24 horas', textos[0])
		self.assertIn('soporte', textos[0])
		self.assertNotIn('renovada por', textos[0])

	def test_registra_advertencia_con_empresa_plan_y_tipo(self):
		self._suscripcion(timedelta(days=25))
		with self.assertLogs('empresas.views', level='WARNING') as capturado:
			self.client.get(self._url(tipo_plan='mensual'))
		linea = '\n'.join(capturado.output)
		self.assertIn(f'empresa_id={self.empresa.id}', linea)
		self.assertIn(f'plan_id={self.plan.id}', linea)
		self.assertIn('tipo_plan=mensual', linea)

	def test_tipo_plan_invalido_da_404_y_no_cambia_nada(self):
		self._suscripcion(timedelta(days=25))
		antes = self._estado()
		respuesta = self.client.get(self._url(tipo_plan='semanal'))
		self.assertEqual(respuesta.status_code, 404)
		self.assertEqual(self._estado(), antes)

	def test_plan_inexistente_da_404_y_no_cambia_nada(self):
		self._suscripcion(timedelta(days=25))
		antes = self._estado()
		respuesta = self.client.get(self._url(plan_id=999999))
		self.assertEqual(respuesta.status_code, 404)
		self.assertEqual(self._estado(), antes)

	def test_plan_inexistente_sin_suscripcion_no_crea_ninguna(self):
		respuesta = self.client.get(self._url(plan_id=999999))
		self.assertEqual(respuesta.status_code, 404)
		self.assertFalse(SuscripcionEmpresa.objects.filter(empresa=self.empresa).exists())

	def test_anonimo_es_redirigido_al_login_sin_cambios(self):
		self._suscripcion(timedelta(days=25))
		antes = self._estado()
		self.client.logout()
		respuesta = self.client.get(self._url())
		self.assertEqual(respuesta.status_code, 302)
		self.assertIn('login', respuesta['Location'])
		self.assertEqual(self._estado(), antes)


class AdminSuscripcionFechasTests(TestCase):
	"""S6: en el admin de Django las fechas se calculan solas y no se pueden editar.

	El sitio admin exige OTP, así que se prueban las piezas del ModelAdmin directamente
	(`save_model`, `get_readonly_fields`, `get_form`) desde `admin.site._registry`.
	"""

	def setUp(self):
		self.empresa = Empresa.objects.create(nombre='Fechas', slug='fechas-admin')
		self.plan = Plan.objects.create(nombre='Basico')
		self.superadmin = User.objects.create_superuser('super_fechas', 'f@example.com', 'Clave-prueba-123')
		self.modelo_admin = admin.site._registry[SuscripcionEmpresa]
		self.request = RequestFactory().post('/')
		self.request.user = self.superadmin

	def _crear_desde_admin(self, tipo_plan):
		obj = SuscripcionEmpresa(empresa=self.empresa, plan=self.plan, tipo_plan=tipo_plan)
		antes = timezone.now()
		self.modelo_admin.save_model(self.request, obj, None, change=False)
		despues = timezone.now()
		return SuscripcionEmpresa.objects.get(pk=obj.pk), antes, despues

	def test_crear_mensual_calcula_inicio_y_vencimiento(self):
		sub, antes, despues = self._crear_desde_admin('mensual')
		self.assertTrue(antes <= sub.fecha_inicio <= despues)
		self.assertTrue(timedelta(days=28) <= sub.fecha_vencimiento - sub.fecha_inicio <= timedelta(days=31))
		self.assertEqual(sub.fecha_vencimiento.time(), sub.fecha_inicio.time())

	def test_crear_anual_calcula_un_ano(self):
		sub, antes, despues = self._crear_desde_admin('anual')
		self.assertTrue(antes <= sub.fecha_inicio <= despues)
		self.assertTrue(timedelta(days=365) <= sub.fecha_vencimiento - sub.fecha_inicio <= timedelta(days=366))
		self.assertEqual(sub.fecha_vencimiento.year, sub.fecha_inicio.year + 1)

	def test_crear_ignora_fechas_que_traiga_el_objeto(self):
		obj = SuscripcionEmpresa(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=timezone.now() - timedelta(days=400),
			fecha_vencimiento=timezone.now() - timedelta(days=370),
		)
		self.modelo_admin.save_model(self.request, obj, None, change=False)
		sub = SuscripcionEmpresa.objects.get(pk=obj.pk)
		self.assertGreater(sub.fecha_vencimiento, timezone.now() + timedelta(days=27))
		self.assertGreater(sub.fecha_inicio, timezone.now() - timedelta(minutes=5))

	def test_fechas_son_de_solo_lectura_al_agregar_y_al_cambiar(self):
		existente = SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=timezone.now(), fecha_vencimiento=timezone.now() + timedelta(days=30))
		for obj in (None, existente):
			with self.subTest(obj=obj):
				solo_lectura = self.modelo_admin.get_readonly_fields(self.request, obj)
				self.assertIn('fecha_inicio', solo_lectura)
				self.assertIn('fecha_vencimiento', solo_lectura)
				formulario = self.modelo_admin.get_form(self.request, obj, fields=None)
				self.assertNotIn('fecha_inicio', formulario.base_fields)
				self.assertNotIn('fecha_vencimiento', formulario.base_fields)

	def test_cambiar_tipo_de_plan_no_recalcula_las_fechas(self):
		sub, _, _ = self._crear_desde_admin('mensual')
		inicio, vencimiento = sub.fecha_inicio, sub.fecha_vencimiento
		sub.tipo_plan = 'anual'
		self.modelo_admin.save_model(self.request, sub, None, change=True)
		sub = SuscripcionEmpresa.objects.get(pk=sub.pk)
		self.assertEqual(sub.tipo_plan, 'anual')
		self.assertEqual((sub.fecha_inicio, sub.fecha_vencimiento), (inicio, vencimiento))

	def test_el_admin_explica_que_el_cambio_aplica_en_la_proxima_renovacion(self):
		descripciones = ' '.join(
			str(opciones.get('description', ''))
			for _, opciones in self.modelo_admin.get_fieldsets(self.request, None))
		self.assertIn('próxima renovación', descripciones)
		self.assertIn('automáticamente', descripciones)


class AccionAdminSoloSuperusuarioTests(TestCase):
	"""M1 (L15): la acción de renovar del admin solo la puede ejecutar un superusuario."""

	def setUp(self):
		self.empresa = Empresa.objects.create(nombre='M1', slug='m1-admin')
		self.plan = Plan.objects.create(nombre='Basico')
		self.suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=timezone.now() - timedelta(days=28),
			fecha_vencimiento=timezone.now() + timedelta(days=2),
		)
		self.modelo_admin = admin.site._registry[SuscripcionEmpresa]

	def _estado(self):
		s = SuscripcionEmpresa.objects.get(pk=self.suscripcion.pk)
		return s.fecha_inicio, s.fecha_vencimiento, s.tipo_plan, s.plan_id

	def _ejecutar(self, usuario):
		request = RequestFactory().post('/')
		request.user = usuario
		mensajes = []
		with mock.patch.object(
			self.modelo_admin, 'message_user',
			side_effect=lambda req, texto, level=None: mensajes.append((str(texto), level)),
		):
			self.modelo_admin.renovar_suscripciones(
				request, SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk))
		return mensajes

	def test_personal_sin_superusuario_recibe_error_y_no_cambia_nada(self):
		personal = User.objects.create_user('staff_m1', 'st@example.com', 'Clave-prueba-123', is_staff=True)
		antes = self._estado()
		mensajes = self._ejecutar(personal)
		self.assertEqual(self._estado(), antes)
		self.assertEqual(len(mensajes), 1, mensajes)
		texto, nivel = mensajes[0]
		self.assertIn('superadministrador', texto)
		self.assertEqual(nivel, 'ERROR')

	def test_la_accion_no_se_ofrece_al_personal_sin_superusuario(self):
		personal = User.objects.create_user('staff_m1b', 'stb@example.com', 'Clave-prueba-123', is_staff=True)
		request = RequestFactory().get('/')
		request.user = personal
		self.assertNotIn('renovar_suscripciones', self.modelo_admin.get_actions(request))

	def test_superusuario_si_renueva(self):
		superusuario = User.objects.create_superuser('super_m1', 'sm@example.com', 'Clave-prueba-123')
		antes = self._estado()
		self._ejecutar(superusuario)
		self.assertGreaterEqual(self._estado()[1], antes[1] + timedelta(days=28))
		request = RequestFactory().get('/')
		request.user = superusuario
		self.assertIn('renovar_suscripciones', self.modelo_admin.get_actions(request))



class EmpresaSinSuscripcionTests(TestCase):
	"""S7 (defensa): una empresa sin suscripción se trata como suspendida (no hay acceso gratis)."""

	def setUp(self):
		from .testing import crear_empresa_con_dueno
		self.empresa, self.dueno = crear_empresa_con_dueno('sin-suscripcion', suscripcion=False)
		self.plan = Plan.objects.create(nombre='Pro')

	def _suscribir(self, vence_en):
		ahora = timezone.now().replace(microsecond=0)
		return SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=ahora - timedelta(days=5), fecha_vencimiento=ahora + vence_en,
		)

	def test_acceso_activo_es_falso_sin_suscripcion(self):
		self.assertFalse(Empresa.objects.get(pk=self.empresa.pk).acceso_activo)

	def test_acceso_activo_es_verdadero_con_suscripcion_vigente(self):
		self._suscribir(timedelta(days=10))
		self.assertTrue(Empresa.objects.get(pk=self.empresa.pk).acceso_activo)

	def test_usuario_de_empresa_sin_suscripcion_va_a_cuenta_suspendida(self):
		self.client.force_login(self.dueno)
		respuesta = self.client.get(reverse('dashboard_router'))
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)

	def test_pagina_de_cuenta_suspendida_carga_sin_suscripcion(self):
		self.client.force_login(self.dueno)
		respuesta = self.client.get(reverse('cuenta_suspendida'))
		self.assertEqual(respuesta.status_code, 200)

	def test_usuario_de_empresa_con_suscripcion_vigente_no_es_bloqueado(self):
		self._suscribir(timedelta(days=10))
		self.client.force_login(self.dueno)
		respuesta = self.client.get(reverse('dashboard_router'))
		self.assertNotEqual(respuesta.get('Location'), reverse('cuenta_suspendida'))

	def test_superadmin_no_se_ve_afectado(self):
		superadmin = User.objects.create_superuser('super_sin_sub', 'ss@example.com', 'Clave-prueba-123')
		self.client.force_login(superadmin)
		respuesta = self.client.get(reverse('dashboard_router'))
		self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)


class PagoExitosoSuperadminTests(TestCase):
	"""B2 (L15): un superadmin sin empresa que abre `pago_exitoso` no debe dar 500."""

	def test_superadmin_sin_empresa_va_a_su_panel_saas(self):
		# Antes volvía al router con un mensaje de "sin empresa"; ahora `requiere_rol_dueño`
		# lo manda directo a `dashboard_saas` sin ejecutar la vista.
		plan = Plan.objects.create(nombre='Pro')
		superadmin = User.objects.create_superuser('super_pago', 'sp@example.com', 'Clave-prueba-123')
		self.client.force_login(superadmin)
		respuesta = self.client.get(reverse('pago_exitoso', args=[plan.id, 'mensual']))
		self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)


class AdminNoBorraEmpresasNiSuscripcionesTests(TestCase):
	"""S7: el admin de Django no permite borrar Empresa ni SuscripcionEmpresa.

	El sitio admin exige OTP, así que se prueban los ModelAdmin directamente.
	"""

	def setUp(self):
		self.superusuario = User.objects.create_superuser('super_adm_del', 'sad@example.com', 'Clave-prueba-123')
		self.request = RequestFactory().get('/')
		self.request.user = self.superusuario

	def test_has_delete_permission_es_falso_para_empresa_y_suscripcion(self):
		for modelo in (Empresa, SuscripcionEmpresa):
			modelo_admin = admin.site._registry[modelo]
			self.assertFalse(modelo_admin.has_delete_permission(self.request), modelo.__name__)
			self.assertFalse(modelo_admin.has_delete_permission(self.request, obj=modelo()), modelo.__name__)

	def test_no_se_ofrece_la_accion_de_borrado_masivo(self):
		for modelo in (Empresa, SuscripcionEmpresa):
			acciones = admin.site._registry[modelo].get_actions(self.request)
			self.assertNotIn('delete_selected', acciones, modelo.__name__)

	def test_otros_modelos_conservan_el_borrado(self):
		modelo_admin = admin.site._registry[Plan]
		self.assertTrue(modelo_admin.has_delete_permission(self.request))
		self.assertIn('delete_selected', modelo_admin.get_actions(self.request))


class PantallaPagoSuscripcionVencidaTests(TestCase):
	"""Pantalla de pago cuando la suscripción terminó: datos seguros, textos claros y casos vacíos."""

	def setUp(self):
		from empresas.testing import crear_empresa_con_dueno
		self.empresa, self.dueno = crear_empresa_con_dueno('pantalla-pago', suscripcion=False)
		self.plan = Plan.objects.create(
			nombre="Plan de Edwin's </script><b>x</b>", descripcion="Incluye todo lo que necesitas, ¡y más!",
			precio_mensual='10.00', precio_anual='100.00',
		)
		self.client.force_login(self.dueno)

	def vencer(self):
		ahora = timezone.now()
		return SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan,
			fecha_inicio=ahora - timedelta(days=31), fecha_vencimiento=ahora - timedelta(days=1),
		)

	def pagina(self):
		respuesta = self.client.get(reverse('cuenta_suspendida'))
		self.assertEqual(respuesta.status_code, 200)
		return respuesta.content.decode()

	def test_los_planes_llegan_al_js_con_json_script_y_escapados(self):
		self.vencer()
		html = self.pagina()
		self.assertIn('id="planes-data"', html)
		self.assertNotIn("JSON.parse('", html)
		self.assertNotIn('</script><b>x</b>', html)

	def test_muestra_cuando_vencio_y_el_plan_anterior(self):
		suscripcion = self.vencer()
		html = self.pagina()
		self.assertIn('Venció el', html)
		self.assertIn(timezone.localtime(suscripcion.fecha_vencimiento).strftime('%d/%m/%Y'), html)

	def test_sin_suscripcion_explica_que_no_hay_plan_activo(self):
		html = self.pagina()
		self.assertIn('no tiene un plan activo', html)
		self.assertNotIn('Venció el', html)

	def test_sin_planes_configurados_lo_avisa_en_vez_de_mostrar_cero(self):
		self.vencer()
		SuscripcionEmpresa.objects.update(plan=None)
		Plan.objects.all().delete()
		html = self.pagina()
		self.assertIn('Todavía no hay planes disponibles', html)
		self.assertNotIn('id="btnContinue"', html)

	def test_el_texto_de_whatsapp_va_codificado_en_la_url(self):
		self.vencer()
		ConfiguracionSaaS.objects.create(telefono_whatsapp='593999999999', transferencia_active=True)
		html = self.pagina()
		self.assertIn('https://wa.me/593999999999?text=Hola%2C', html)

	def test_formularios_conservan_csrf_endpoints_y_campos(self):
		self.vencer()
		html = self.pagina()
		self.assertIn(f'action="{reverse("reportar_transferencia")}"', html)
		self.assertIn(f'action="{reverse("crear_ticket")}"', html)
		self.assertGreaterEqual(html.count('name="csrfmiddlewaretoken"'), 2)
		for campo in ('plan_id', 'tipo_plan', 'titular_cuenta', 'cedula_cuenta',
		              'comprobante', 'asunto', 'categoria', 'mensaje', 'adjunto'):
			self.assertIn(f'name="{campo}"', html)
		self.assertIn('/empresa/pagar/', html)

	def test_el_boton_solo_pasa_a_enviando_si_el_formulario_es_valido(self):
		# El evento submit solo ocurre después de la validación del navegador;
		# un onclick cambiaba el botón aunque faltara un campo obligatorio.
		self.vencer()
		html = self.pagina()
		self.assertNotIn('onclick="this.innerHTML', html)
		self.assertEqual(html.count('onsubmit="marcarEnviando(this)"'), 2)


# --- T10 (3.9.13, S11): comprobante de pago de la suscripción por transferencia o tarjeta ---

PNG_VALIDO = b'\x89PNG\r\n\x1a\n' + b'0' * 64
JPG_VALIDO = b'\xff\xd8\xff\xe0' + b'0' * 64
GIF_VALIDO = b'GIF89a' + b'0' * 64
WEBP_VALIDO = b'RIFF\x24\x00\x00\x00WEBPVP8 ' + b'0' * 64
PDF_VALIDO = b'%PDF-1.4\n' + b'0' * 64

MENSAJE_DATOS_INVALIDOS = "Elige un plan y si es mensual o anual antes de enviar el comprobante."
MENSAJE_TIPO_ARCHIVO = "El comprobante debe ser una imagen o PDF (JPG, PNG, WEBP, GIF o PDF)."
MENSAJE_TAMANO = "El comprobante pesa demasiado: el máximo es 5 MB."
MENSAJE_METODO = "Elige cómo pagaste: transferencia o tarjeta."
MENSAJE_SIN_EMPRESA = "Tu usuario no pertenece a ninguna empresa, así que no puede reportar pagos."


def comprobante(nombre='comprobante.png', contenido=PNG_VALIDO, tipo='image/png'):
	return SimpleUploadedFile(nombre, contenido, content_type=tipo)


class ComprobanteSuscripcionBase(TestCase):
	"""Los comprobantes se guardan en una carpeta temporal: en las pruebas nunca se sube nada a Cloudinary."""

	def setUp(self):
		self.media = tempfile.mkdtemp()
		storages = {**settings.STORAGES, 'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}}
		ajustes = override_settings(MEDIA_ROOT=self.media, STORAGES=storages)
		ajustes.enable()
		self.addCleanup(shutil.rmtree, self.media, True)
		self.addCleanup(ajustes.disable)

	def archivos_guardados(self):
		return sum(len(archivos) for _, _, archivos in os.walk(self.media))

	def textos(self, respuesta):
		return [str(m) for m in get_messages(respuesta.wsgi_request)]


class ReportarComprobanteTests(ComprobanteSuscripcionBase):
	"""S11 (1) y (3): cada comprobante queda como pago pendiente con su método; lo inválido no crea nada."""

	def setUp(self):
		super().setUp()
		# Empresa suspendida por falta de pago: el caso real de quien sube un comprobante.
		self.empresa, self.dueno = crear_empresa_con_dueno('comprobante', suscripcion=False)
		self.plan = Plan.objects.create(nombre='Pro', precio_mensual='10.50', precio_anual='99.90')
		self.url = reverse('reportar_transferencia')
		self.client.force_login(self.dueno)

	def datos(self, **cambios):
		datos = {
			'metodo': 'transferencia', 'plan_id': self.plan.id, 'tipo_plan': 'mensual',
			'titular_cuenta': 'Juan Pérez', 'cedula_cuenta': '0999999999', 'comprobante': comprobante(),
		}
		datos.update(cambios)
		return {clave: valor for clave, valor in datos.items() if valor is not None}

	def conteos(self):
		return ComprobantePagoSuscripcion.objects.count(), Ticket.objects.count(), MensajeTicket.objects.count()

	def assertRechazado(self, respuesta, texto):
		"""Redirige con el mensaje en español y no deja ningún registro ni archivo."""
		self.assertEqual(respuesta.status_code, 302)
		self.assertIn(texto, self.textos(respuesta))
		self.assertEqual(self.conteos(), (0, 0, 0))
		self.assertEqual(self.archivos_guardados(), 0)

	# --- método y datos guardados ---

	def test_transferencia_deja_un_comprobante_pendiente_con_su_ticket(self):
		respuesta = self.client.post(self.url, self.datos(), follow=True)
		self.assertEqual(respuesta.redirect_chain[-1][0], reverse('cuenta_suspendida'))
		self.assertEqual(self.conteos(), (1, 1, 1))
		pago = ComprobantePagoSuscripcion.objects.get()
		self.assertEqual((pago.metodo, pago.estado), ('transferencia', 'pendiente'))
		self.assertEqual((pago.empresa, pago.plan, pago.tipo_plan), (self.empresa, self.plan, 'mensual'))
		self.assertEqual(pago.monto, Decimal('10.50'))
		self.assertEqual((pago.titular, pago.cedula), ('Juan Pérez', '0999999999'))
		self.assertEqual(pago.creado_por, self.dueno)
		self.assertEqual(pago.motivo_rechazo, '')
		self.assertIsNone(pago.revisado_por)
		self.assertIsNone(pago.revisado_en)
		ticket = Ticket.objects.get()
		self.assertEqual(pago.ticket, ticket)
		self.assertEqual((ticket.empresa, ticket.categoria, ticket.prioridad), (self.empresa, 'facturacion', 'alta'))
		self.assertIn('Plan Pro (MENSUAL)', ticket.asunto)
		self.assertEqual(ticket.mensajes.get().adjunto.name, pago.comprobante.name)
		self.assertTrue(any('Comprobante enviado' in t for t in self.textos(respuesta)))

	def test_tarjeta_deja_un_comprobante_pendiente_con_metodo_tarjeta_y_su_ticket(self):
		respuesta = self.client.post(self.url, self.datos(metodo='tarjeta', tipo_plan='anual'), follow=True)
		self.assertEqual(respuesta.redirect_chain[-1][0], reverse('cuenta_suspendida'))
		self.assertEqual(self.conteos(), (1, 1, 1))
		pago = ComprobantePagoSuscripcion.objects.get()
		self.assertEqual((pago.metodo, pago.estado, pago.tipo_plan), ('tarjeta', 'pendiente', 'anual'))
		self.assertEqual(pago.monto, Decimal('99.90'))
		ticket = Ticket.objects.get()
		self.assertEqual(pago.ticket, ticket)
		self.assertIn('tarjeta', ticket.mensajes.get().mensaje.lower())
		self.assertTrue(any('Comprobante enviado' in t for t in self.textos(respuesta)))

	def test_sin_metodo_se_toma_como_transferencia(self):
		self.client.post(self.url, self.datos(metodo=None))
		self.assertEqual(ComprobantePagoSuscripcion.objects.get().metodo, 'transferencia')

	def test_metodo_invalido_no_crea_nada(self):
		for metodo in ('efectivo', 'TARJETA', ''):
			with self.subTest(metodo=metodo):
				self.assertRechazado(self.client.post(self.url, self.datos(metodo=metodo)), MENSAJE_METODO)

	def test_el_monto_sale_del_plan_y_no_cambia_si_el_plan_cambia_despues(self):
		self.client.post(self.url, self.datos(tipo_plan='anual', monto='0.01'))
		Plan.objects.filter(pk=self.plan.pk).update(precio_anual='500.00')
		self.assertEqual(ComprobantePagoSuscripcion.objects.get().monto, Decimal('99.90'))

	def test_guarda_los_datos_del_archivo_para_leerlo_despues(self):
		contenido = PDF_VALIDO + b'x' * 100
		self.client.post(self.url, self.datos(comprobante=comprobante('Mi Pago #1.pdf', contenido, 'application/pdf')))
		pago = ComprobantePagoSuscripcion.objects.get()
		self.assertEqual(pago.nombre_original, 'Mi Pago #1.pdf')
		self.assertEqual(pago.tipo_contenido, 'application/pdf')
		self.assertEqual(pago.tamano, len(contenido))
		self.assertEqual(pago.sha256, hashlib.sha256(contenido).hexdigest())
		# Ruta estable por empresa, con nombre propio y la extensión del tipo real.
		self.assertRegex(pago.comprobante.name, r'^pagos/comprobantes/empresa-%d/[0-9a-f]{32}\.pdf$' % self.empresa.id)
		with pago.comprobante.open('rb') as archivo:
			self.assertEqual(archivo.read(), contenido)

	def test_titular_y_cedula_largos_se_recortan_sin_error(self):
		self.client.post(self.url, self.datos(titular_cuenta='x' * 500, cedula_cuenta='9' * 100))
		pago = ComprobantePagoSuscripcion.objects.get()
		self.assertEqual((len(pago.titular), len(pago.cedula)), (150, 20))

	# --- quién puede enviarlo ---

	def test_un_dueno_suspendido_por_falta_de_pago_puede_subir_el_comprobante(self):
		# Sin suscripción la empresa está bloqueada: el middleware solo deja pasar las rutas de pago.
		self.assertRedirects(self.client.get(reverse('lista_empleados')), reverse('cuenta_suspendida'),
							 fetch_redirect_response=False)
		respuesta = self.client.post(self.url, self.datos())
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
		self.assertEqual(self.conteos(), (1, 1, 1))

	def test_un_dueno_con_la_suscripcion_vencida_tambien_puede_subirlo(self):
		ahora = timezone.now()
		SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan,
			fecha_inicio=ahora - timedelta(days=31), fecha_vencimiento=ahora - timedelta(days=1),
		)
		self.client.post(self.url, self.datos(metodo='tarjeta'))
		self.assertEqual(self.conteos(), (1, 1, 1))

	def test_las_demas_rutas_siguen_bloqueadas_para_la_empresa_suspendida(self):
		for nombre in ('lista_empleados', 'lista_roles'):
			self.assertRedirects(self.client.get(reverse(nombre)), reverse('cuenta_suspendida'),
								 fetch_redirect_response=False)

	def test_get_no_crea_nada(self):
		respuesta = self.client.get(self.url)
		self.assertRedirects(respuesta, reverse('cuenta_suspendida'), fetch_redirect_response=False)
		self.assertEqual(self.conteos(), (0, 0, 0))

	def test_un_empleado_no_puede_subir_comprobantes(self):
		empleado = User.objects.create_user('empleado_comprobante', None, 'Clave-prueba-123')
		UserProfile.objects.update_or_create(user=empleado, defaults={'empresa': self.empresa, 'rol': 'employee'})
		self.client.force_login(empleado)
		respuesta = self.client.post(self.url, self.datos())
		self.assertIn(respuesta.status_code, (302, 403))
		self.assertEqual(self.conteos(), (0, 0, 0))

	def test_anonimo_va_al_login_y_no_crea_nada(self):
		self.client.logout()
		respuesta = self.client.post(self.url, self.datos())
		self.assertEqual(respuesta.status_code, 302)
		self.assertIn('login', respuesta['Location'])
		self.assertEqual(self.conteos(), (0, 0, 0))

	# --- validación 1: tamaño máximo en una constante con nombre ---

	def test_el_tamano_maximo_es_5_mb_en_una_constante(self):
		self.assertEqual(MAX_TAMANO_COMPROBANTE, 5 * 1024 * 1024)

	def test_un_comprobante_de_5_mb_mas_un_byte_se_rechaza(self):
		grande = comprobante('grande.png', PNG_VALIDO + b'0' * (MAX_TAMANO_COMPROBANTE - len(PNG_VALIDO) + 1))
		self.assertEqual(grande.size, MAX_TAMANO_COMPROBANTE + 1)
		self.assertRechazado(self.client.post(self.url, self.datos(comprobante=grande)), MENSAJE_TAMANO)

	def test_un_comprobante_de_exactamente_5_mb_se_acepta(self):
		justo = comprobante('justo.png', PNG_VALIDO + b'0' * (MAX_TAMANO_COMPROBANTE - len(PNG_VALIDO)))
		self.assertEqual(justo.size, MAX_TAMANO_COMPROBANTE)
		self.client.post(self.url, self.datos(comprobante=justo))
		self.assertEqual(ComprobantePagoSuscripcion.objects.get().tamano, MAX_TAMANO_COMPROBANTE)

	# --- validación 2: solo imagen o PDF reales, por sus primeros bytes ---

	def test_acepta_jpg_jpeg_png_webp_gif_y_pdf_reales(self):
		casos = [
			('foto.jpg', JPG_VALIDO, 'image/jpeg'), ('foto.jpeg', JPG_VALIDO, 'image/jpeg'),
			('foto.png', PNG_VALIDO, 'image/png'), ('foto.webp', WEBP_VALIDO, 'image/webp'),
			('foto.gif', GIF_VALIDO, 'image/gif'), ('pago.pdf', PDF_VALIDO, 'application/pdf'),
			('FOTO.PNG', PNG_VALIDO, 'image/png'),
		]
		for nombre, contenido, tipo in casos:
			with self.subTest(nombre=nombre):
				ComprobantePagoSuscripcion.objects.all().delete()
				self.client.post(self.url, self.datos(comprobante=comprobante(nombre, contenido, tipo)))
				self.assertEqual(ComprobantePagoSuscripcion.objects.get().tipo_contenido, tipo)

	def test_un_pdf_con_bytes_de_png_se_rechaza(self):
		falso = comprobante('pago.pdf', PNG_VALIDO, 'application/pdf')
		self.assertRechazado(self.client.post(self.url, self.datos(comprobante=falso)), MENSAJE_TIPO_ARCHIVO)

	def test_un_png_con_texto_se_rechaza(self):
		falso = comprobante('foto.png', b'<html>no soy una imagen</html>', 'image/png')
		self.assertRechazado(self.client.post(self.url, self.datos(comprobante=falso)), MENSAJE_TIPO_ARCHIVO)

	def test_otros_archivos_falsos_o_de_otro_tipo_se_rechazan(self):
		casos = [
			('virus.exe', b'MZ' + b'0' * 64, 'application/octet-stream'),
			('foto.jpg', PDF_VALIDO, 'image/jpeg'),
			('foto.webp', b'RIFF\x24\x00\x00\x00WAVEfmt ' + b'0' * 64, 'image/webp'),
			('sin_extension', PNG_VALIDO, 'image/png'),
		]
		for nombre, contenido, tipo in casos:
			with self.subTest(nombre=nombre):
				self.assertRechazado(
					self.client.post(self.url, self.datos(comprobante=comprobante(nombre, contenido, tipo))),
					MENSAJE_TIPO_ARCHIVO)

	# --- validación 3: superadmin sin empresa, sin error 500 ---

	def test_un_superadmin_va_a_su_panel_saas_y_no_se_crea_nada(self):
		# Antes recibía un mensaje de "sin empresa"; ahora `requiere_rol_dueño` lo manda a `dashboard_saas`.
		superadmin = User.objects.create_superuser('super_sin_empresa', 'se@example.com', 'Clave-prueba-123')
		self.client.force_login(superadmin)
		respuesta = self.client.post(self.url, self.datos())
		self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)
		self.assertEqual(self.conteos(), (0, 0, 0))
		self.assertEqual(self.archivos_guardados(), 0)

	# --- validación 4: plan_id gigante = plan inválido, sin error 500 ---

	def test_un_plan_id_gigante_se_trata_como_plan_invalido(self):
		for plan_id in ('99999999999999999999', '9' * 400, '2147483648'):
			with self.subTest(plan_id=plan_id):
				self.assertRechazado(self.client.post(self.url, self.datos(plan_id=plan_id)), MENSAJE_DATOS_INVALIDOS)

	def test_plan_id_negativo_decimal_o_unicode_es_invalido(self):
		for plan_id in ('-1', '0', '1.5', '²', ' '):
			with self.subTest(plan_id=plan_id):
				respuesta = self.client.post(self.url, self.datos(plan_id=plan_id))
				self.assertEqual(respuesta.status_code, 302)
				self.assertEqual(self.conteos(), (0, 0, 0))

	# --- B1 (T9) se conserva ---

	def test_b1_sin_tipo_de_plan_y_plan_no_numerico_siguen_con_su_mensaje(self):
		self.assertRechazado(self.client.post(self.url, self.datos(tipo_plan=None)), MENSAJE_DATOS_INVALIDOS)
		self.assertRechazado(self.client.post(self.url, self.datos(plan_id='abc')), MENSAJE_DATOS_INVALIDOS)
		self.assertRechazado(self.client.post(self.url, self.datos(tipo_plan='semanal')), MENSAJE_DATOS_INVALIDOS)

	def test_sin_comprobante_o_sin_plan_no_crea_nada(self):
		texto = "Debe seleccionar un plan y adjuntar el comprobante de transferencia."
		self.assertRechazado(self.client.post(self.url, self.datos(comprobante=None)), texto)
		self.assertRechazado(self.client.post(self.url, self.datos(plan_id=None)), texto)


class PantallaComprobanteTests(ComprobanteSuscripcionBase):
	"""S11 (1) y (2): la pantalla de pago del dueño ofrece subir el comprobante y muestra su estado."""

	def setUp(self):
		super().setUp()
		self.empresa, self.dueno = crear_empresa_con_dueno('pantalla-comprobante', suscripcion=False)
		self.plan = Plan.objects.create(nombre='Plan Oro', precio_mensual='10.00', precio_anual='100.00')
		self.config = ConfiguracionSaaS.objects.create(transferencia_active=True, banco_pichincha='Cta. 123')
		self.client.force_login(self.dueno)

	def pago(self, empresa=None, **campos):
		datos = dict(
			empresa=empresa or self.empresa, plan=self.plan, tipo_plan='mensual', monto='10.00',
			titular='Juan', cedula='0999999999', comprobante='pagos/comprobantes/x.png', creado_por=self.dueno,
		)
		datos.update(campos)
		return ComprobantePagoSuscripcion.objects.create(**datos)

	def pagina(self):
		respuesta = self.client.get(reverse('cuenta_suspendida'))
		self.assertEqual(respuesta.status_code, 200)
		return respuesta.content.decode()

	def test_ofrece_pagar_con_tarjeta_con_el_mismo_formulario_y_una_explicacion(self):
		html = self.pagina()
		self.assertIn('Pagué con tarjeta', html)
		self.assertIn('onclick="mostrarTarjeta()"', html)
		self.assertIn('fuera de DanStore', html)
		# Un solo formulario de comprobante, con el método en un campo oculto.
		self.assertEqual(html.count(f'action="{reverse("reportar_transferencia")}"'), 1)
		self.assertIn('name="metodo"', html)
		self.assertIn('value="transferencia"', html)
		for campo in ('plan_id', 'tipo_plan', 'titular_cuenta', 'cedula_cuenta', 'comprobante'):
			self.assertIn(f'name="{campo}"', html)

	def test_el_pago_con_tarjeta_se_ofrece_aunque_la_transferencia_este_apagada(self):
		ConfiguracionSaaS.objects.update(transferencia_active=False)
		html = self.pagina()
		self.assertIn('onclick="mostrarTarjeta()"', html)
		self.assertNotIn('onclick="mostrarTransferencia()"', html)

	def test_las_pasarelas_solo_se_muestran_si_estan_activadas(self):
		metodos = ('stripe', 'paypal', 'payphone', 'mercadopago', 'coinbase', 'razorpay')
		html = self.pagina()
		for metodo in metodos:
			self.assertNotIn(f"procesarPago('{metodo}')", html)
		ConfiguracionSaaS.objects.update(stripe_active=True, razorpay_active=True)
		html = self.pagina()
		self.assertIn("procesarPago('stripe')", html)
		self.assertIn("procesarPago('razorpay')", html)
		self.assertNotIn("procesarPago('paypal')", html)

	def test_con_un_comprobante_pendiente_avisa_que_esta_en_revision(self):
		pago = self.pago(metodo='tarjeta')
		html = self.pagina()
		self.assertIn('Tu comprobante está en revisión', html)
		self.assertIn('Plan Oro', html)
		self.assertIn(timezone.localtime(pago.creado_en).strftime('%d/%m/%Y'), html)

	def test_sin_comprobantes_no_muestra_ningun_aviso(self):
		html = self.pagina()
		self.assertNotIn('Tu comprobante está en revisión', html)
		self.assertNotIn('Tu comprobante fue rechazado', html)

	def test_con_el_ultimo_comprobante_rechazado_muestra_el_motivo(self):
		self.pago(estado='rechazado', motivo_rechazo='La imagen no se lee')
		html = self.pagina()
		self.assertIn('Tu comprobante fue rechazado', html)
		self.assertIn('La imagen no se lee', html)
		self.assertNotIn('Tu comprobante está en revisión', html)

	def test_un_comprobante_nuevo_pendiente_reemplaza_el_aviso_del_rechazo(self):
		viejo = self.pago(estado='rechazado', motivo_rechazo='Borroso')
		ComprobantePagoSuscripcion.objects.filter(pk=viejo.pk).update(creado_en=timezone.now() - timedelta(days=1))
		self.pago()
		html = self.pagina()
		self.assertIn('Tu comprobante está en revisión', html)
		self.assertNotIn('Borroso', html)

	def test_un_rechazo_viejo_no_se_muestra_si_el_ultimo_fue_aprobado(self):
		viejo = self.pago(estado='rechazado', motivo_rechazo='Borroso')
		ComprobantePagoSuscripcion.objects.filter(pk=viejo.pk).update(creado_en=timezone.now() - timedelta(days=2))
		self.pago(estado='aprobado')
		html = self.pagina()
		self.assertNotIn('Borroso', html)
		self.assertNotIn('Tu comprobante está en revisión', html)

	def test_no_muestra_los_comprobantes_de_otra_empresa(self):
		otra, _ = crear_empresa_con_dueno('otra-comprobante')
		self.pago(empresa=otra)
		self.pago(empresa=otra, estado='rechazado', motivo_rechazo='Motivo ajeno')
		html = self.pagina()
		self.assertNotIn('Tu comprobante está en revisión', html)
		self.assertNotIn('Motivo ajeno', html)
		self.assertNotIn('Tu comprobante fue rechazado', html)


class ComprobanteAdminDjangoTests(TestCase):
	"""S11.5: el archivo y sus datos se pueden consultar en el admin de Django, solo lectura."""

	def setUp(self):
		self.empresa, self.dueno = crear_empresa_con_dueno('admin-comprobante')
		self.plan = Plan.objects.create(nombre='Pro')
		self.pago = ComprobantePagoSuscripcion.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual', monto='10.00', titular='Ana', cedula='1',
			comprobante='pagos/comprobantes/empresa-1/x.png', nombre_original='x.png',
			tipo_contenido='image/png', tamano=10, sha256='a' * 64,
		)
		self.admin = admin.site._registry[ComprobantePagoSuscripcion]
		self.request = RequestFactory().get('/')
		self.request.user = User.objects.create_superuser('super_admin_comp', 'sa@example.com', 'Clave-prueba-123')

	def test_esta_registrado_y_expone_los_datos_del_archivo_como_solo_lectura(self):
		for campo in ('comprobante', 'nombre_original', 'tipo_contenido', 'tamano', 'sha256', 'metodo', 'estado'):
			self.assertIn(campo, self.admin.get_readonly_fields(self.request, self.pago))

	def test_nadie_lo_crea_edita_ni_borra_desde_el_admin(self):
		self.assertFalse(self.admin.has_add_permission(self.request))
		self.assertFalse(self.admin.has_change_permission(self.request, self.pago))
		self.assertFalse(self.admin.has_delete_permission(self.request, self.pago))
		self.assertNotIn('delete_selected', self.admin.get_actions(self.request))



class UmbralStockBajoConfiguracionTests(TestCase):
    """Sprint 2 (S4): el dueño elige cuándo hay "poco stock". Tienda T1: se edita en Productos, no en la tienda."""

    MENSAJE = 'El umbral de poco stock debe ser un número entero entre 1 y 1000.'
    GUARDADO = 'Ajustes de inventario guardados.'

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('umbral-a')
        self.dueno.profile.onboarding_completado = True
        self.dueno.profile.save(update_fields=['onboarding_completado'])
        self.client.force_login(self.dueno)
        self.url = reverse('ajustes_inventario')

    def guardar(self, umbral):
        return self.client.post(self.url, {'umbral_stock_bajo': umbral}, follow=True)

    def valor(self):
        self.empresa.refresh_from_db()
        return self.empresa.umbral_stock_bajo

    def test_el_valor_inicial_es_2_y_el_formulario_lo_muestra(self):
        self.assertEqual(self.valor(), 2)
        resp = self.client.get(self.url)
        self.assertContains(resp, 'name="umbral_stock_bajo"')
        self.assertContains(resp, 'Poco stock')

    def test_la_configuracion_de_la_tienda_ya_no_tiene_el_umbral(self):
        resp = self.client.get(reverse('configuracion_tienda'))
        self.assertNotContains(resp, 'name="umbral_stock_bajo"')
        self.client.post(reverse('configuracion_tienda'), {'nombre_empresa': 'Umbral-A', 'umbral_stock_bajo': '9'})
        self.assertEqual(self.valor(), 2)

    def test_un_umbral_valido_se_guarda(self):
        resp = self.guardar('7')
        self.assertEqual(self.valor(), 7)
        self.assertContains(resp, self.GUARDADO)

    def test_cero_se_rechaza_con_mensaje_en_espanol_y_no_cambia_nada(self):
        self.guardar('5')
        resp = self.guardar('0')
        self.assertEqual(self.valor(), 5)
        self.assertContains(resp, self.MENSAJE)
        self.assertNotContains(resp, self.GUARDADO)

    def test_negativo_texto_vacio_decimal_y_demasiado_grande_se_rechazan(self):
        for malo in ('-3', 'abc', '', '1001', '2.5'):
            resp = self.guardar(malo)
            self.assertEqual(self.valor(), 2, malo)
            self.assertContains(resp, self.MENSAJE)

    def test_el_umbral_de_una_empresa_no_cambia_el_de_otra(self):
        otra, _ = crear_empresa_con_dueno('umbral-b')
        self.guardar('8')
        otra.refresh_from_db()
        self.assertEqual(otra.umbral_stock_bajo, 2)

    def test_sin_productos_en_el_plan_no_se_entra(self):
        from empresas.testing import plan_con_modulos
        empresa, dueno = crear_empresa_con_dueno('umbral-sin-prod', plan=plan_con_modulos('ventas'))
        self.client.force_login(dueno)
        self.assertEqual(self.client.post(self.url, {'umbral_stock_bajo': '9'}).status_code, 302)
        empresa.refresh_from_db()
        self.assertEqual(empresa.umbral_stock_bajo, 2)


class ColorDeMarcaPorDefectoTests(TestCase):
	"""L5 del rediseño: el color es personalizable; quien no elige uno ve el índigo del diseño."""

	def test_una_empresa_nueva_arranca_en_indigo(self):
		self.assertEqual(Empresa.objects.create(nombre='Nueva', slug='nueva-color').color_primario, '#4338CA')

	def test_la_migracion_cambia_solo_el_azul_de_fabrica(self):
		import importlib
		from django.apps import apps as apps_reales
		migracion = importlib.import_module('empresas.migrations.0030_color_primario_indigo')
		sin_elegir = Empresa.objects.create(nombre='Sin elegir', slug='sin-elegir', color_primario='#0d6efd')
		mayusculas = Empresa.objects.create(nombre='Mayusculas', slug='mayusculas', color_primario='#0D6EFD')
		elegido = Empresa.objects.create(nombre='Elegido', slug='elegido', color_primario='#9F1239')
		migracion.pasar_a_indigo(apps_reales, None)
		for empresa, esperado in ((sin_elegir, '#4338CA'), (mayusculas, '#4338CA'), (elegido, '#9F1239')):
			empresa.refresh_from_db()
			self.assertEqual(empresa.color_primario, esperado)

	def test_guardar_la_tienda_sin_color_usa_el_indigo(self):
		from empresas.testing import crear_empresa_con_dueno
		empresa, dueno = crear_empresa_con_dueno('tienda-sin-color')
		self.client.force_login(dueno)
		self.client.post(reverse('configuracion_tienda'), {'nombre': empresa.nombre})
		empresa.refresh_from_db()
		self.assertNotEqual(empresa.color_primario, '#0d6efd')
