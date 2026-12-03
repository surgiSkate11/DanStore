"""S11 (T10, 3.9.11): panel de pagos por transferencia del superadmin (aprobar y rechazar un comprobante)."""
import shutil
import tempfile
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from empresas.models import Empresa, PagoTransferencia, Plan, SuscripcionEmpresa
from empresas.testing import crear_empresa_con_dueno


def almacenamiento_de_prueba():
	"""Comprobantes en el disco local (en las pruebas no se sube nada a Cloudinary)."""
	storages = {nombre: dict(valor) for nombre, valor in settings.STORAGES.items()}
	storages['default'] = {'BACKEND': 'django.core.files.storage.FileSystemStorage'}
	return override_settings(STORAGES=storages)


@almacenamiento_de_prueba()
class PagosTransferenciaPanelTests(TestCase):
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
		self.url_lista = reverse('saas_pagos_transferencia')

	def crear_pago(self, **campos):
		datos = dict(
			empresa=self.empresa, plan=self.plan, tipo_plan='mensual', monto='10.00',
			titular='Juan Pérez', cedula='0999999999', comprobante='pagos/comprobantes/recibo.png',
			creado_por=self.dueno,
		)
		datos.update(campos)
		return PagoTransferencia.objects.create(**datos)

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
		aprobado = self.crear_pago(estado='aprobado', titular='Ya Aprobado')
		PagoTransferencia.objects.filter(pk=aprobado.pk).update(creado_en=self.ahora + timedelta(hours=1))
		self.client.force_login(self.superadmin)
		respuesta = self.client.get(self.url_lista)
		self.assertEqual(respuesta.status_code, 200)
		html = respuesta.content.decode()
		for texto in ('Pagos-Panel', 'Premium', 'Mensual', '10.00', 'Juan Pérez', '0999999999',
		              timezone.localtime(self.pago.creado_en).strftime('%d/%m/%Y'),
		              self.pago.comprobante.url):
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

	def test_aprobar_una_vencida_renueva_desde_hoy_con_el_plan_pagado_y_reactiva(self):
		Empresa.objects.filter(pk=self.empresa.pk).update(activa=False)
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url_aprobar(), follow=True)
		self.assertEqual(respuesta.redirect_chain[-1][0], self.url_lista)
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual(s.plan, self.plan)
		self.assertGreater(s.fecha_vencimiento, timezone.now() + timedelta(days=27))
		self.assertLess(s.fecha_vencimiento, timezone.now() + timedelta(days=32))
		self.assertTrue(Empresa.objects.get(pk=self.empresa.pk).activa)
		pago = PagoTransferencia.objects.get(pk=self.pago.pk)
		self.assertEqual(pago.estado, 'aprobado')
		self.assertEqual(pago.revisado_por, self.superadmin)
		self.assertIsNotNone(pago.revisado_en)
		self.assertTrue(any('aprobado' in t for t in self.textos(respuesta)))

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
		SuscripcionEmpresa.objects.filter(empresa=self.empresa).update(
			fecha_inicio=inicio, fecha_vencimiento=vencimiento)
		self.client.force_login(self.superadmin)
		self.client.post(self.url_aprobar())
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual(s.fecha_inicio, inicio)
		self.assertGreaterEqual(s.fecha_vencimiento, vencimiento + timedelta(days=28))
		self.assertLessEqual(s.fecha_vencimiento, vencimiento + timedelta(days=31))
		self.assertEqual(s.plan, self.plan)
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).estado, 'aprobado')

	def test_aprobar_no_reactiva_una_empresa_con_suspension_manual(self):
		Empresa.objects.filter(pk=self.empresa.pk).update(activa=False, suspension_manual=True)
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url_aprobar(), follow=True)
		self.assertFalse(Empresa.objects.get(pk=self.empresa.pk).activa)
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).estado, 'aprobado')
		self.assertTrue(any('suspensión administrativa' in t for t in self.textos(respuesta)))

	def test_aprobar_sin_suscripcion_la_crea_con_el_plan_y_el_tipo_pagados(self):
		SuscripcionEmpresa.objects.filter(empresa=self.empresa).delete()
		Empresa.objects.filter(pk=self.empresa.pk).update(activa=False)
		self.client.force_login(self.superadmin)
		self.client.post(self.url_aprobar())
		self.assertEqual(SuscripcionEmpresa.objects.filter(empresa=self.empresa).count(), 1)
		s = SuscripcionEmpresa.objects.get(empresa=self.empresa)
		self.assertEqual(s.plan, self.plan)
		self.assertEqual(s.tipo_plan, 'mensual')
		self.assertGreater(s.fecha_vencimiento, timezone.now() + timedelta(days=27))
		self.assertTrue(Empresa.objects.get(pk=self.empresa.pk).activa)
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).estado, 'aprobado')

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
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).estado, 'rechazado')
		self.assertTrue(any('ya fue revisado' in t for t in self.textos(respuesta)))

	def test_pago_inexistente_da_404(self):
		self.client.force_login(self.superadmin)
		self.assertEqual(self.client.post(reverse('saas_aprobar_pago', args=[99999])).status_code, 404)

	# --- rechazar ---

	def test_rechazar_guarda_el_motivo_y_no_toca_la_suscripcion(self):
		antes = self.estado()
		self.client.force_login(self.superadmin)
		respuesta = self.client.post(self.url_rechazar(), {'motivo': '  La imagen no se lee  '}, follow=True)
		pago = PagoTransferencia.objects.get(pk=self.pago.pk)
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
		pago = PagoTransferencia.objects.get(pk=self.pago.pk)
		self.assertEqual(pago.estado, 'pendiente')
		self.assertEqual(pago.motivo_rechazo, '')
		self.assertIsNone(pago.revisado_por)
		self.assertEqual(self.estado(), antes)

	def test_rechazar_dos_veces_o_uno_ya_aprobado_no_cambia_nada(self):
		self.client.force_login(self.superadmin)
		self.client.post(self.url_rechazar(), {'motivo': 'Primero'})
		self.client.post(self.url_rechazar(), {'motivo': 'Segundo'})
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).motivo_rechazo, 'Primero')
		aprobado = self.crear_pago(estado='aprobado')
		respuesta = self.client.post(self.url_rechazar(aprobado), {'motivo': 'Tarde'}, follow=True)
		self.assertEqual(PagoTransferencia.objects.get(pk=aprobado.pk).estado, 'aprobado')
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
		pago = PagoTransferencia.objects.get(pk=self.pago.pk)
		self.assertEqual((pago.estado, pago.motivo_rechazo, pago.revisado_por), ('pendiente', '', None))

	def test_el_dueno_de_la_empresa_suspendida_tampoco_puede_aprobar_su_propio_pago(self):
		antes = self.estado()
		self.client.force_login(self.dueno)
		self.assertIn(self.client.post(self.url_aprobar()).status_code, (302, 403))
		self.assertEqual(self.estado(), antes)
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).estado, 'pendiente')

	def test_get_no_cambia_nada_ni_siquiera_para_el_superadmin(self):
		antes = self.estado()
		self.client.force_login(self.superadmin)
		self.assertEqual(self.client.get(self.url_aprobar()).status_code, 403)
		self.assertEqual(self.client.get(self.url_rechazar()).status_code, 403)
		self.assertEqual(self.estado(), antes)
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).estado, 'pendiente')

	def test_anonimo_no_aprueba(self):
		antes = self.estado()
		respuesta = self.client.post(self.url_aprobar())
		self.assertEqual(respuesta.status_code, 302)
		self.assertEqual(self.estado(), antes)
		self.assertEqual(PagoTransferencia.objects.get(pk=self.pago.pk).estado, 'pendiente')


@almacenamiento_de_prueba()
class PagosNoSeEditanNiBorranDesdeElModuloTests(TestCase):
	"""S11: un pago es historial de dinero; solo se aprueba o rechaza desde Pagos."""

	def setUp(self):
		carpeta = tempfile.mkdtemp()
		self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
		ajustes = override_settings(MEDIA_ROOT=carpeta)
		ajustes.enable()
		self.addCleanup(ajustes.disable)
		self.superadmin = User.objects.create_superuser('super_pagos_mod', 'pm@example.com', 'Clave-prueba-123')
		empresa, dueno = crear_empresa_con_dueno('pagos-modulo')
		plan = Plan.objects.create(nombre='Basico', precio_mensual='10.00', precio_anual='100.00')
		self.pago = PagoTransferencia.objects.create(
			empresa=empresa, plan=plan, tipo_plan='mensual', monto='10.00', titular='Ana', cedula='0999999999',
			comprobante=SimpleUploadedFile('c.pdf', b'%PDF-1.4 x', content_type='application/pdf'), creado_por=dueno,
		)
		self.client.force_login(self.superadmin)

	def test_no_se_borra(self):
		self.client.post(reverse('saas_eliminar_registro', args=['empresas', 'pagotransferencia', self.pago.id]))
		self.assertTrue(PagoTransferencia.objects.filter(pk=self.pago.pk).exists())

	def test_no_se_edita_y_manda_a_pagos(self):
		url = reverse('saas_editar_registro', args=['empresas', 'pagotransferencia', self.pago.id])
		for respuesta in (self.client.get(url), self.client.post(url, {'estado': 'aprobado'})):
			self.assertRedirects(respuesta, reverse('saas_pagos_transferencia'), fetch_redirect_response=False)
		self.pago.refresh_from_db()
		self.assertEqual(self.pago.estado, 'pendiente')
