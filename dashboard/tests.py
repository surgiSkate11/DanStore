from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.utils import timezone

from empresas.models import ComprobantePagoSuscripcion, Empresa, Plan, SuscripcionEmpresa
from empresas.testing import crear_empresa_con_dueno


class XFrameOptionsTests(TestCase):
    def test_paginas_del_sitio_no_se_pueden_embeber(self):
        respuesta = self.client.get(reverse('login'))
        self.assertEqual(respuesta['X-Frame-Options'], 'DENY')

    def test_tienda_publica_se_puede_embeber_en_la_vista_previa_propia(self):
        empresa = Empresa.objects.create(nombre='Panaderia', slug='panaderia')
        respuesta = self.client.get(reverse('tienda_publica', args=[empresa.slug]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['X-Frame-Options'], 'SAMEORIGIN')


@override_settings(
    SECURE_SSL_REDIRECT=True,
    SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
)
class RedireccionHttpsTests(TestCase):
    def test_http_redirige_a_https(self):
        respuesta = self.client.get('/login/')
        self.assertEqual(respuesta.status_code, 301)
        self.assertEqual(respuesta['Location'], 'https://testserver/login/')

    def test_peticion_https_del_proxy_no_redirige(self):
        respuesta = self.client.get('/login/', HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(respuesta.status_code, 200)

    def test_healthcheck_de_railway_en_la_raiz_no_redirige_a_https(self):
        with self.settings(SECURE_REDIRECT_EXEMPT=settings.SECURE_REDIRECT_EXEMPT):
            respuesta = self.client.get('/')
        self.assertNotEqual(respuesta.status_code, 301)


class RenovarSuscripcionTests(TestCase):
	"""S3/S5: solo el superadmin renueva, por POST y dentro de la ventana de 7 días."""

	def setUp(self):
		self.empresa, self.dueno = crear_empresa_con_dueno('renueva', suscripcion=False)
		self.plan = Plan.objects.create(nombre='Basico')
		self.inicio = (timezone.now() - timedelta(days=27)).replace(microsecond=0)
		self.vencimiento = (timezone.now() + timedelta(days=3)).replace(microsecond=0)
		self.suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=self.inicio, fecha_vencimiento=self.vencimiento,
		)
		self.url = reverse('saas_renovar_suscripcion', args=[self.suscripcion.id])
		self.superadmin = User.objects.create_superuser('super', 's@example.com', 'Clave-prueba-123')

	def _fechas(self):
		s = SuscripcionEmpresa.objects.get(pk=self.suscripcion.pk)
		return s.fecha_inicio, s.fecha_vencimiento

	def _mover_vencimiento(self, delta):
		SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).update(
			fecha_vencimiento=timezone.now() + delta)
		return self._fechas()

	def test_superadmin_renueva_3_dias_antes_sumando_desde_el_vencimiento(self):
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url)
		self.assertEqual(respuesta.status_code, 302)
		inicio, vencimiento = self._fechas()
		# Mensual: vencimiento anterior + 1 mes (misma hora), inicio intacto.
		self.assertEqual(inicio, self.inicio)
		self.assertGreaterEqual(vencimiento, self.vencimiento + timedelta(days=28))
		self.assertLessEqual(vencimiento, self.vencimiento + timedelta(days=31))
		self.assertEqual(vencimiento.time(), self.vencimiento.time())

	def test_renovar_8_dias_antes_se_rechaza_con_mensaje_y_no_cambia_nada(self):
		antes = self._mover_vencimiento(timedelta(days=8))
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url, follow=True)
		self.assertEqual(self._fechas(), antes)
		textos = [str(m) for m in get_messages(respuesta.wsgi_request)]
		self.assertTrue(any('7 días' in t and 'no puede renovarse' in t for t in textos), textos)

	def test_renovar_dentro_de_la_ventana_si_se_permite(self):
		antes = self._mover_vencimiento(timedelta(days=7) - timedelta(minutes=1))
		self.client.force_login(self.superadmin)
		self.client.post(self.url)
		self.assertGreater(self._fechas()[1], antes[1])

	def test_renovar_una_vencida_si_se_permite(self):
		antes = self._mover_vencimiento(-timedelta(days=2))
		self.client.force_login(self.superadmin)
		self.client.post(self.url)
		self.assertGreater(self._fechas()[1], antes[1] + timedelta(days=30))

	def test_dueno_de_empresa_no_puede_renovar(self):
		antes = self._fechas()
		self.client.force_login(self.dueno)
		respuesta = self.client.post(self.url)
		self.assertIn(respuesta.status_code, (302, 403))
		self.assertEqual(self._fechas(), antes)

	def test_dueno_de_una_suscripcion_vencida_tampoco_puede_renovar(self):
		antes = self._mover_vencimiento(-timedelta(days=2))
		self.client.force_login(self.dueno)
		respuesta = self.client.post(self.url)
		self.assertIn(respuesta.status_code, (302, 403))
		self.assertEqual(self._fechas(), antes)

	def test_get_no_renueva_ni_siquiera_al_superadmin(self):
		antes = self._fechas()
		self.client.force_login(self.superadmin)
		respuesta = self.client.get(self.url)
		self.assertEqual(respuesta.status_code, 403)
		self.assertEqual(self._fechas(), antes)

	def test_anonimo_no_renueva(self):
		antes = self._fechas()
		respuesta = self.client.post(self.url)
		self.assertEqual(respuesta.status_code, 302)
		self.assertEqual(self._fechas(), antes)

	def test_suscripcion_sin_plan_no_se_renueva(self):
		SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).update(plan=None)
		antes = self._fechas()
		self.client.force_login(self.superadmin)
		self.client.post(self.url)
		self.assertEqual(self._fechas(), antes)


class BotonRenovarEnInquilinosTests(TestCase):
	"""S2/S5: las listas de inquilinos ofrecen renovar por fila, solo al superadmin."""

	def setUp(self):
		self.plan = Plan.objects.create(nombre='Basico')
		self.superadmin = User.objects.create_superuser('super_inq', 'si@example.com', 'Clave-prueba-123')
		self.cerca, self.dueno_cerca = crear_empresa_con_dueno('cerca', suscripcion=False)
		self.lejos, _ = crear_empresa_con_dueno('lejos', suscripcion=False)
		self.sin_plan, _ = crear_empresa_con_dueno('sinplan', suscripcion=False)
		self.sin_suscripcion, _ = crear_empresa_con_dueno('sinsuscripcion', suscripcion=False)
		ahora = timezone.now()
		self.sub_cerca = self._suscripcion(self.cerca, self.plan, ahora + timedelta(days=3))
		self.sub_lejos = self._suscripcion(self.lejos, self.plan, ahora + timedelta(days=20))
		self.sub_sin_plan = self._suscripcion(self.sin_plan, None, ahora + timedelta(days=3))

	def _suscripcion(self, empresa, plan, vencimiento):
		return SuscripcionEmpresa.objects.create(
			empresa=empresa, plan=plan, tipo_plan='mensual',
			fecha_inicio=vencimiento - timedelta(days=30), fecha_vencimiento=vencimiento.replace(microsecond=0),
		)

	def _url_renovar(self, suscripcion):
		return reverse('saas_renovar_suscripcion', args=[suscripcion.id])

	def _fechas(self, suscripcion):
		s = SuscripcionEmpresa.objects.get(pk=suscripcion.pk)
		return s.fecha_inicio, s.fecha_vencimiento

	def _formulario_de(self, html, url):
		"""Devuelve el <form> cuyo action es `url`, o None."""
		for formulario in re.findall(r'<form\b.*?</form>', html, flags=re.S):
			if f'action="{url}"' in formulario:
				return formulario
		return None

	def _paginas(self):
		return [reverse('saas_empresas'), reverse('dashboard_saas')]

	def test_superadmin_ve_el_boton_dentro_de_la_ventana_con_post_y_csrf(self):
		self.client.force_login(self.superadmin)
		for pagina in self._paginas():
			with self.subTest(pagina=pagina):
				html = self.client.get(pagina).content.decode()
				formulario = self._formulario_de(html, self._url_renovar(self.sub_cerca))
				self.assertIsNotNone(formulario, 'falta el botón de renovar')
				self.assertRegex(formulario, r'(?i)method="POST"')
				self.assertIn('csrfmiddlewaretoken', formulario)

	def test_no_hay_boton_para_una_empresa_con_20_dias_restantes(self):
		self.client.force_login(self.superadmin)
		for pagina in self._paginas():
			with self.subTest(pagina=pagina):
				html = self.client.get(pagina).content.decode()
				self.assertIsNone(self._formulario_de(html, self._url_renovar(self.sub_lejos)))

	def test_no_hay_boton_para_una_suscripcion_sin_plan(self):
		self.client.force_login(self.superadmin)
		for pagina in self._paginas():
			with self.subTest(pagina=pagina):
				html = self.client.get(pagina).content.decode()
				self.assertIsNone(self._formulario_de(html, self._url_renovar(self.sub_sin_plan)))

	def test_empresa_sin_suscripcion_se_muestra_sin_error_y_sin_boton(self):
		self.client.force_login(self.superadmin)
		respuesta = self.client.get(reverse('saas_empresas'))
		self.assertEqual(respuesta.status_code, 200)
		html = respuesta.content.decode()
		self.assertIn('Sin suscripción', html)
		# Solo la empresa "cerca" tiene botón: ni la de sin suscripción ni otras.
		self.assertEqual(html.count('/renovar-suscripcion/'), 1)

	def test_dueno_no_puede_ver_las_listas_de_inquilinos(self):
		for pagina in self._paginas():
			with self.subTest(pagina=pagina):
				self.client.force_login(self.dueno_cerca)
				respuesta = self.client.get(pagina)
				self.assertEqual(respuesta.status_code, 403)
				self.assertNotIn('/renovar-suscripcion/', respuesta.content.decode())

	def test_dueno_no_renueva_ni_con_el_formulario_de_la_lista(self):
		antes = self._fechas(self.sub_cerca)
		self.client.force_login(self.dueno_cerca)
		respuesta = self.client.post(self._url_renovar(self.sub_cerca), {'next': reverse('saas_empresas')})
		self.assertIn(respuesta.status_code, (302, 403))
		self.assertEqual(self._fechas(self.sub_cerca), antes)

	def test_enviar_el_formulario_renueva_desde_el_vencimiento_y_vuelve_a_la_lista(self):
		inicio, vencimiento = self._fechas(self.sub_cerca)
		self.client.force_login(self.superadmin)
		for pagina in self._paginas():
			with self.subTest(pagina=pagina):
				SuscripcionEmpresa.objects.filter(pk=self.sub_cerca.pk).update(
					fecha_inicio=inicio, fecha_vencimiento=vencimiento)
				html = self.client.get(pagina).content.decode()
				formulario = self._formulario_de(html, self._url_renovar(self.sub_cerca))
				self.assertIn('name="next"', formulario)
				respuesta = self.client.post(self._url_renovar(self.sub_cerca), {'next': pagina}, follow=True)
				self.assertRedirects(respuesta, pagina)
				nuevo_inicio, nuevo_vencimiento = self._fechas(self.sub_cerca)
				self.assertEqual(nuevo_inicio, inicio)
				self.assertGreaterEqual(nuevo_vencimiento, vencimiento + timedelta(days=28))
				self.assertLessEqual(nuevo_vencimiento, vencimiento + timedelta(days=31))
				textos = [str(m) for m in get_messages(respuesta.wsgi_request)]
				self.assertTrue(any('renovada' in t and self.cerca.nombre in t for t in textos), textos)

	def test_next_externo_se_ignora(self):
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self._url_renovar(self.sub_cerca), {'next': 'https://malo.example.com/'})
		self.assertEqual(respuesta.status_code, 302)
		self.assertNotIn('malo.example.com', respuesta['Location'])

	def test_renovar_sin_next_conserva_el_destino_anterior(self):
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self._url_renovar(self.sub_cerca))
		self.assertEqual(
			respuesta['Location'],
			reverse('saas_listar_registros', args=['empresas', 'suscripcionempresa']))

	def test_renovar_fuera_de_ventana_desde_la_lista_no_cambia_nada(self):
		antes = self._fechas(self.sub_lejos)
		self.client.force_login(self.superadmin)
		self.client.post(self._url_renovar(self.sub_lejos), {'next': reverse('saas_empresas')})
		self.assertEqual(self._fechas(self.sub_lejos), antes)


class FechasSuscripcionSaasTests(TestCase):
	"""S6: el módulo de base de datos calcula las fechas solo y no deja editarlas."""

	def setUp(self):
		self.superadmin = User.objects.create_superuser('super_fechas', 'sf@example.com', 'Clave-prueba-123')
		self.plan = Plan.objects.create(nombre='Basico')
		self.empresa = Empresa.objects.create(nombre='Fechas Saas', slug='fechas-saas')
		self.client.force_login(self.superadmin)

	def _url_crear(self):
		return reverse('saas_crear_registro', args=['empresas', 'suscripcionempresa'])

	def _url_editar(self, sub):
		return reverse('saas_editar_registro', args=['empresas', 'suscripcionempresa', sub.id])

	def _existente(self):
		return SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=(timezone.now() - timedelta(days=10)).replace(microsecond=0),
			fecha_vencimiento=(timezone.now() + timedelta(days=20)).replace(microsecond=0))

	def _fechas(self, sub):
		s = SuscripcionEmpresa.objects.get(pk=sub.pk)
		return s.fecha_inicio, s.fecha_vencimiento

	def test_crear_calcula_las_fechas_segun_tipo_plan_e_ignora_las_enviadas(self):
		respuesta = self.client.post(self._url_crear(), {
			'empresa': self.empresa.id, 'plan': self.plan.id, 'tipo_plan': 'anual',
			'fecha_inicio': '2001-01-01 00:00:00', 'fecha_vencimiento': '2001-02-01 00:00:00',
		})
		self.assertEqual(respuesta.status_code, 302)
		sub = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertGreater(sub.fecha_inicio, timezone.now() - timedelta(minutes=5))
		self.assertTrue(timedelta(days=365) <= sub.fecha_vencimiento - sub.fecha_inicio <= timedelta(days=366))

	def test_formulario_de_edicion_no_tiene_las_fechas_y_avisa_de_la_proxima_renovacion(self):
		sub = self._existente()
		respuesta = self.client.get(self._url_editar(sub))
		campos = respuesta.context['form'].fields
		self.assertNotIn('fecha_inicio', campos)
		self.assertNotIn('fecha_vencimiento', campos)
		ayuda = f"{campos['plan'].help_text} {campos['tipo_plan'].help_text}"
		self.assertIn('próxima renovación', ayuda)

	def test_editar_ignora_fechas_manipuladas(self):
		sub = self._existente()
		antes = self._fechas(sub)
		self.client.post(self._url_editar(sub), {
			'empresa': self.empresa.id, 'plan': self.plan.id, 'tipo_plan': 'mensual',
			'fecha_inicio': '2001-01-01 00:00:00', 'fecha_vencimiento': '2099-01-01 00:00:00',
		})
		self.assertEqual(self._fechas(sub), antes)


class NoSeBorranEmpresasNiSuscripcionesTests(TestCase):
	"""S7 (L6, opción A): el módulo de base de datos no borra Empresa ni SuscripcionEmpresa."""

	MENSAJE = 'Las empresas y sus suscripciones no se borran: para dar de baja una empresa, desactívala.'

	def setUp(self):
		from decimal import Decimal
		from productos.models import Producto
		self.superadmin = User.objects.create_superuser('super_del', 'sd@example.com', 'Clave-prueba-123')
		self.plan = Plan.objects.create(nombre='Basico')
		self.empresa = Empresa.objects.create(nombre='Con Datos', slug='con-datos')
		ahora = timezone.now().replace(microsecond=0)
		self.suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual',
			fecha_inicio=ahora, fecha_vencimiento=ahora + timedelta(days=30))
		self.producto = Producto.objects.create(
			empresa=self.empresa, nombre='Pan', categoria='Panes',
			precio=Decimal('1.00'), stock=5, estado='disponible')
		self.client.force_login(self.superadmin)

	def _eliminar(self, modelo, objeto):
		return self.client.post(
			reverse('saas_eliminar_registro', args=['empresas', modelo, objeto.id]), follow=True)

	def _mensajes(self, respuesta):
		return [str(m) for m in get_messages(respuesta.wsgi_request)]

	def _datos_intactos(self):
		from productos.models import Producto
		self.assertTrue(Empresa.objects.filter(pk=self.empresa.pk).exists())
		self.assertTrue(SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).exists())
		self.assertTrue(Producto.objects.filter(pk=self.producto.pk).exists())

	def test_borrar_suscripcion_se_rechaza_y_no_borra_nada(self):
		respuesta = self._eliminar('suscripcionempresa', self.suscripcion)
		self.assertIn(self.MENSAJE, self._mensajes(respuesta))
		self.assertNotIn('Registro eliminado exitosamente.', self._mensajes(respuesta))
		self._datos_intactos()

	def test_borrar_empresa_se_rechaza_y_no_borra_nada(self):
		respuesta = self._eliminar('empresa', self.empresa)
		self.assertIn(self.MENSAJE, self._mensajes(respuesta))
		self.assertNotIn('Registro eliminado exitosamente.', self._mensajes(respuesta))
		self._datos_intactos()

	def test_el_rechazo_vuelve_a_la_lista_del_modelo(self):
		respuesta = self.client.post(
			reverse('saas_eliminar_registro', args=['empresas', 'empresa', self.empresa.id]))
		self.assertRedirects(
			respuesta, reverse('saas_listar_registros', args=['empresas', 'empresa']),
			fetch_redirect_response=False)

	def test_la_lista_de_empresas_y_suscripciones_no_muestra_boton_de_borrar(self):
		for modelo in ('empresa', 'suscripcionempresa'):
			html = self.client.get(reverse('saas_listar_registros', args=['empresas', modelo])).content.decode()
			self.assertNotIn(reverse('saas_eliminar_registro', args=['empresas', modelo, self.empresa.id]), html, modelo)
			self.assertNotIn('bi-trash3-fill', html, modelo)

	def test_otro_modelo_conserva_boton_y_borrado(self):
		sobrante = Plan.objects.create(nombre='Sobrante')
		html = self.client.get(reverse('saas_listar_registros', args=['empresas', 'plan'])).content.decode()
		self.assertIn(reverse('saas_eliminar_registro', args=['empresas', 'plan', sobrante.id]), html)
		self.assertIn('bi-trash3-fill', html)
		respuesta = self._eliminar('plan', sobrante)
		self.assertIn('Registro eliminado exitosamente.', self._mensajes(respuesta))
		self.assertFalse(Plan.objects.filter(pk=sobrante.pk).exists())

	def test_desactivar_la_empresa_sigue_funcionando_como_baja(self):
		respuesta = self.client.post(reverse('toggle_estado_empresa', args=[self.empresa.id]))
		self.assertEqual(respuesta.status_code, 302)
		self.empresa.refresh_from_db()
		self.assertFalse(self.empresa.activa)


class TiendaPublicaSinSuscripcionTests(TestCase):
	"""S7 (L19): la tienda pública de una empresa sin suscripción o vencida se muestra suspendida."""

	def test_sin_suscripcion_se_muestra_suspendida(self):
		empresa, _ = crear_empresa_con_dueno('tienda-sin-sub', suscripcion=False)
		respuesta = self.client.get(reverse('tienda_publica', args=[empresa.slug]))
		self.assertEqual(respuesta.status_code, 200)
		self.assertTrue(respuesta.context['suspendida'])

	def test_con_suscripcion_vigente_no_se_suspende(self):
		empresa, _ = crear_empresa_con_dueno('tienda-con-sub')
		respuesta = self.client.get(reverse('tienda_publica', args=[empresa.slug]))
		self.assertEqual(respuesta.status_code, 200)
		self.assertFalse(respuesta.context.get('suspendida', False))


class BorrarPlanConSuscripcionesTests(TestCase):
	"""L19: borrar un Plan que tiene suscripciones explica por qué no se puede, sin borrarlo."""

	def test_explica_que_el_plan_esta_en_uso(self):
		superadmin = User.objects.create_superuser('super_plan', 'sp@example.com', 'Clave-prueba-123')
		plan = Plan.objects.create(nombre='En uso')
		empresa, _ = crear_empresa_con_dueno('plan-en-uso', suscripcion=False)
		ahora = timezone.now()
		SuscripcionEmpresa.objects.create(empresa=empresa, plan=plan, fecha_inicio=ahora, fecha_vencimiento=ahora + timedelta(days=30))
		self.client.force_login(superadmin)
		respuesta = self.client.post(reverse('saas_eliminar_registro', args=['empresas', 'plan', plan.id]), follow=True)
		self.assertTrue(Plan.objects.filter(pk=plan.pk).exists())
		self.assertContains(respuesta, 'hay otros registros del sistema que dependen de este')


ALMACEN_LOCAL = {**settings.STORAGES, 'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}}


@override_settings(STORAGES=ALMACEN_LOCAL)
class PagosComprobantesPanelTests(TestCase):
	"""S11 (2): el superadmin aprueba o rechaza cada comprobante una sola vez."""

	def setUp(self):
		self.superadmin = User.objects.create_superuser('super_pagos', 's@example.com', 'Clave-prueba-123')
		self.empresa, self.dueno = crear_empresa_con_dueno('pagos-panel', suscripcion=False)
		self.plan_viejo = Plan.objects.create(nombre='Basico', precio_mensual='5.00', precio_anual='50.00')
		self.plan = Plan.objects.create(nombre='Premium', precio_mensual='10.00', precio_anual='100.00')
		self.ahora = timezone.now().replace(microsecond=0)
		self.suscripcion = SuscripcionEmpresa.objects.create(
			empresa=self.empresa, plan=self.plan_viejo, tipo_plan='mensual',
			fecha_inicio=self.ahora - timedelta(days=33), fecha_vencimiento=self.ahora - timedelta(days=3),
		)
		self.pago = self.crear_pago()
		self.url_lista = reverse('saas_pagos')

	def crear_pago(self, **campos):
		datos = dict(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual', monto='10.00', metodo='transferencia',
			titular='Juan Pérez', cedula='0999999999', comprobante='pagos/comprobantes/recibo.png',
			creado_por=self.dueno,
		)
		datos.update(campos)
		return ComprobantePagoSuscripcion.objects.create(**datos)

	def url_aprobar(self, pago=None):
		return reverse('saas_aprobar_pago', args=[(pago or self.pago).id])

	def url_rechazar(self, pago=None):
		return reverse('saas_rechazar_pago', args=[(pago or self.pago).id])

	def estado(self):
		s = SuscripcionEmpresa.objects.filter(empresa=self.empresa).first()
		fechas = (s.plan_id, s.tipo_plan, s.fecha_inicio, s.fecha_vencimiento) if s else None
		return fechas, Empresa.objects.get(pk=self.empresa.pk).activa

	def textos(self, respuesta):
		return [str(m) for m in get_messages(respuesta.wsgi_request)]

	# --- lista ---

	def test_la_lista_muestra_pendientes_primero_con_todos_los_datos(self):
		aprobado = self.crear_pago(estado='aprobado', titular='Ya Aprobado', metodo='tarjeta')
		ComprobantePagoSuscripcion.objects.filter(pk=aprobado.pk).update(creado_en=self.ahora + timedelta(hours=1))
		self.client.force_login(self.superadmin)
		respuesta = self.client.get(self.url_lista)
		self.assertEqual(respuesta.status_code, 200)
		html = respuesta.content.decode()
		for texto in ('Pagos-Panel', 'Premium', 'Mensual', '10.00', 'Juan Pérez', '0999999999', 'Transferencia', 'Tarjeta',
					  timezone.localtime(self.pago.creado_en).strftime('%d/%m/%Y'), self.pago.comprobante.url):
			self.assertIn(texto, html)
		self.assertLess(html.index('Juan Pérez'), html.index('Ya Aprobado'))
		self.assertIn(self.url_aprobar(), html)
		self.assertIn(self.url_rechazar(), html)
		# Un pago ya revisado no ofrece botones.
		self.assertNotIn(self.url_aprobar(aprobado), html)

	def test_dueno_no_ve_la_lista(self):
		_, dueno_activo = crear_empresa_con_dueno('dueno-activo')
		self.client.force_login(dueno_activo)
		self.assertEqual(self.client.get(self.url_lista).status_code, 403)

	def test_anonimo_va_al_login(self):
		self.assertEqual(self.client.get(self.url_lista).status_code, 302)

	def test_la_navegacion_del_superadmin_enlaza_la_lista(self):
		self.client.force_login(self.superadmin)
		html = self.client.get(reverse('dashboard_saas')).content.decode()
		self.assertIn(f'href="{self.url_lista}"', html)

	# --- aprobar ---

	def test_aprobar_una_vencida_renueva_con_el_plan_pagado_y_reactiva(self):
		Empresa.objects.filter(pk=self.empresa.pk).update(activa=False)
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url_aprobar(), follow=True)
		self.assertEqual(respuesta.redirect_chain[-1][0], self.url_lista)
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual(s.plan, self.plan)
		self.assertGreater(s.fecha_vencimiento, timezone.now() + timedelta(days=27))
		self.assertLess(s.fecha_vencimiento, timezone.now() + timedelta(days=32))
		self.assertTrue(Empresa.objects.get(pk=self.empresa.pk).activa)
		pago = ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk)
		self.assertEqual(pago.estado, 'aprobado')
		self.assertEqual(pago.revisado_por, self.superadmin)
		self.assertIsNotNone(pago.revisado_en)
		self.assertTrue(any('aprobado' in t for t in self.textos(respuesta)))

	def test_aprobar_un_pago_con_tarjeta_renueva_igual(self):
		pago = self.crear_pago(metodo='tarjeta')
		self.client.force_login(self.superadmin)
		self.client.post(self.url_aprobar(pago))
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual(s.plan, self.plan)
		self.assertGreater(s.fecha_vencimiento, timezone.now() + timedelta(days=27))
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=pago.pk).estado, 'aprobado')

	def test_aprobar_un_pago_anual_renueva_un_ano_y_cambia_el_tipo(self):
		pago = self.crear_pago(tipo_plan='anual', monto='100.00')
		self.client.force_login(self.superadmin)
		self.client.post(self.url_aprobar(pago))
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual(s.tipo_plan, 'anual')
		self.assertGreater(s.fecha_vencimiento, timezone.now() + timedelta(days=360))

	def test_aprobar_con_plan_vigente_suma_desde_el_vencimiento_aunque_falten_mas_de_7_dias(self):
		vencimiento = self.ahora + timedelta(days=20)
		inicio = self.ahora - timedelta(days=10)
		SuscripcionEmpresa.objects.filter(empresa=self.empresa).update(fecha_inicio=inicio, fecha_vencimiento=vencimiento)
		self.client.force_login(self.superadmin)
		self.client.post(self.url_aprobar())
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual(s.fecha_inicio, inicio)
		self.assertGreaterEqual(s.fecha_vencimiento, vencimiento + timedelta(days=28))
		self.assertLessEqual(s.fecha_vencimiento, vencimiento + timedelta(days=31))
		self.assertEqual(s.plan, self.plan)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).estado, 'aprobado')

	def test_aprobar_no_reactiva_una_empresa_con_suspension_manual(self):
		Empresa.objects.filter(pk=self.empresa.pk).update(activa=False, suspension_manual=True)
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url_aprobar(), follow=True)
		self.assertFalse(Empresa.objects.get(pk=self.empresa.pk).activa)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).estado, 'aprobado')
		self.assertTrue(any('suspensión administrativa' in t for t in self.textos(respuesta)))

	def test_aprobar_sin_suscripcion_la_crea_con_el_plan_y_el_tipo_pagados(self):
		SuscripcionEmpresa.objects.filter(empresa=self.empresa).delete()
		Empresa.objects.filter(pk=self.empresa.pk).update(activa=False)
		self.client.force_login(self.superadmin)
		self.client.post(self.url_aprobar())
		self.assertEqual(SuscripcionEmpresa.objects.filter(empresa=self.empresa).count(), 1)
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual((s.plan, s.tipo_plan), (self.plan, 'mensual'))
		self.assertGreater(s.fecha_vencimiento, timezone.now() + timedelta(days=27))
		self.assertTrue(Empresa.objects.get(pk=self.empresa.pk).activa)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).estado, 'aprobado')

	def test_aprobar_dos_veces_renueva_una_sola_vez(self):
		self.client.force_login(self.superadmin)
		self.client.post(self.url_aprobar())
		despues_de_la_primera = self.estado()
		respuesta = self.client.post(self.url_aprobar(), follow=True)
		self.assertEqual(self.estado(), despues_de_la_primera)
		self.assertTrue(any('ya fue revisado' in t for t in self.textos(respuesta)), self.textos(respuesta))

	def test_un_pago_rechazado_no_se_puede_aprobar(self):
		self.client.force_login(self.superadmin)
		self.client.post(self.url_rechazar(), {'motivo': 'Borroso'})
		antes = self.estado()
		respuesta = self.client.post(self.url_aprobar(), follow=True)
		self.assertEqual(self.estado(), antes)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).estado, 'rechazado')
		self.assertTrue(any('ya fue revisado' in t for t in self.textos(respuesta)))

	def test_pago_inexistente_da_404(self):
		self.client.force_login(self.superadmin)
		self.assertEqual(self.client.post(reverse('saas_aprobar_pago', args=[99999])).status_code, 404)
		self.assertEqual(self.client.post(reverse('saas_rechazar_pago', args=[99999]), {'motivo': 'x'}).status_code, 404)

	# --- rechazar ---

	def test_rechazar_guarda_el_motivo_y_no_toca_la_suscripcion(self):
		antes = self.estado()
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url_rechazar(), {'motivo': '  La imagen no se lee  '}, follow=True)
		pago = ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk)
		self.assertEqual(pago.estado, 'rechazado')
		self.assertEqual(pago.motivo_rechazo, 'La imagen no se lee')
		self.assertEqual(pago.revisado_por, self.superadmin)
		self.assertIsNotNone(pago.revisado_en)
		self.assertEqual(self.estado(), antes)
		self.assertTrue(any('rechazado' in t for t in self.textos(respuesta)))

	def test_rechazar_sin_motivo_no_cambia_nada(self):
		antes = self.estado()
		self.client.force_login(self.superadmin)
		for datos in ({}, {'motivo': '   '}):
			respuesta = self.client.post(self.url_rechazar(), datos, follow=True)
			self.assertTrue(any('motivo' in t for t in self.textos(respuesta)), self.textos(respuesta))
		pago = ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk)
		self.assertEqual((pago.estado, pago.motivo_rechazo, pago.revisado_por, pago.revisado_en), ('pendiente', '', None, None))
		self.assertEqual(self.estado(), antes)

	def test_el_motivo_se_recorta_a_500_caracteres(self):
		self.client.force_login(self.superadmin)
		self.client.post(self.url_rechazar(), {'motivo': 'm' * 800})
		self.assertEqual(len(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).motivo_rechazo), 500)

	def test_rechazar_dos_veces_o_uno_ya_aprobado_no_cambia_nada(self):
		self.client.force_login(self.superadmin)
		self.client.post(self.url_rechazar(), {'motivo': 'Primero'})
		self.client.post(self.url_rechazar(), {'motivo': 'Segundo'})
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).motivo_rechazo, 'Primero')
		aprobado = self.crear_pago(estado='aprobado')
		respuesta = self.client.post(self.url_rechazar(aprobado), {'motivo': 'Tarde'}, follow=True)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=aprobado.pk).estado, 'aprobado')
		self.assertTrue(any('ya fue revisado' in t for t in self.textos(respuesta)))

	def test_el_dueno_ve_el_motivo_del_rechazo_en_su_pantalla_de_pago(self):
		self.client.force_login(self.superadmin)
		self.client.post(self.url_rechazar(), {'motivo': 'El monto no coincide'})
		self.client.force_login(self.dueno)
		html = self.client.get(reverse('cuenta_suspendida')).content.decode()
		self.assertIn('El monto no coincide', html)

	# --- permisos ---

	def test_dueno_no_puede_aprobar_ni_rechazar(self):
		antes = self.estado()
		_, dueno_activo = crear_empresa_con_dueno('dueno-activo')
		self.client.force_login(dueno_activo)
		self.assertEqual(self.client.post(self.url_aprobar()).status_code, 403)
		self.assertEqual(self.client.post(self.url_rechazar(), {'motivo': 'x'}).status_code, 403)
		self.assertEqual(self.estado(), antes)
		pago = ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk)
		self.assertEqual((pago.estado, pago.motivo_rechazo, pago.revisado_por), ('pendiente', '', None))

	def test_el_dueno_de_la_empresa_suspendida_tampoco_puede_aprobar_su_propio_pago(self):
		antes = self.estado()
		self.client.force_login(self.dueno)
		self.assertIn(self.client.post(self.url_aprobar()).status_code, (302, 403))
		self.assertEqual(self.estado(), antes)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).estado, 'pendiente')

	def test_get_no_cambia_nada_ni_siquiera_para_el_superadmin(self):
		antes = self.estado()
		self.client.force_login(self.superadmin)
		self.assertEqual(self.client.get(self.url_aprobar()).status_code, 403)
		self.assertEqual(self.client.get(self.url_rechazar()).status_code, 403)
		self.assertEqual(self.estado(), antes)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).estado, 'pendiente')

	def test_anonimo_no_aprueba(self):
		antes = self.estado()
		respuesta = self.client.post(self.url_aprobar())
		self.assertEqual(respuesta.status_code, 302)
		self.assertEqual(self.estado(), antes)
		self.assertEqual(ComprobantePagoSuscripcion.objects.get(pk=self.pago.pk).estado, 'pendiente')


@override_settings(STORAGES=ALMACEN_LOCAL)
class ComprobantesNoSeTocanDesdeElModuloTests(TestCase):
	"""S11: un comprobante es historial de dinero; solo se aprueba o rechaza desde Pagos."""

	def setUp(self):
		self.superadmin = User.objects.create_superuser('super_pagos_mod', 'pm@example.com', 'Clave-prueba-123')
		empresa, dueno = crear_empresa_con_dueno('pagos-modulo')
		plan = Plan.objects.create(nombre='Basico', precio_mensual='10.00', precio_anual='100.00')
		self.pago = ComprobantePagoSuscripcion.objects.create(
			empresa=empresa, plan=plan, tipo_plan='mensual', monto='10.00', titular='Ana', cedula='0999999999',
			comprobante='pagos/comprobantes/c.pdf', creado_por=dueno,
		)
		self.client.force_login(self.superadmin)

	def test_no_se_borra(self):
		url = reverse('saas_eliminar_registro', args=['empresas', 'comprobantepagosuscripcion', self.pago.id])
		respuesta = self.client.post(url, follow=True)
		self.assertTrue(ComprobantePagoSuscripcion.objects.filter(pk=self.pago.pk).exists())
		self.assertContains(respuesta, 'no se borran')

	def test_no_se_edita_y_manda_a_pagos(self):
		url = reverse('saas_editar_registro', args=['empresas', 'comprobantepagosuscripcion', self.pago.id])
		for respuesta in (self.client.get(url), self.client.post(url, {'estado': 'aprobado'})):
			self.assertRedirects(respuesta, reverse('saas_pagos'), fetch_redirect_response=False)
		self.pago.refresh_from_db()
		self.assertEqual(self.pago.estado, 'pendiente')

	def test_no_se_crea_a_mano_y_manda_a_pagos(self):
		url = reverse('saas_crear_registro', args=['empresas', 'comprobantepagosuscripcion'])
		for respuesta in (self.client.get(url), self.client.post(url, {'estado': 'aprobado'})):
			self.assertRedirects(respuesta, reverse('saas_pagos'), fetch_redirect_response=False)
		self.assertEqual(ComprobantePagoSuscripcion.objects.count(), 1)

	def test_los_demas_modelos_siguen_pudiendo_borrarse(self):
		plan = Plan.objects.create(nombre='Sin uso')
		self.client.post(reverse('saas_eliminar_registro', args=['empresas', 'plan', plan.id]))
		self.assertFalse(Plan.objects.filter(pk=plan.pk).exists())
