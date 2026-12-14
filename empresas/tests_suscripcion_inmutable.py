"""Lote 3b: anual vigente no pasa a mensual, cancelar con confirmación, pagos revisados inmutables."""
from datetime import timedelta
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import ComprobantePagoSuscripcion, PagoSuscripcion, Plan, SuscripcionEmpresa
from .testing import crear_empresa_con_dueno

MENSAJE = "Este plan se definió como anual y no puede cambiarse a mensual."


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('anual', suscripcion=False)
        self.plan = Plan.objects.create(nombre='Pro', precio_mensual=Decimal('10'), precio_anual=Decimal('100'))
        ahora = timezone.now()
        self.suscripcion = SuscripcionEmpresa.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='anual',
            fecha_inicio=ahora - timedelta(days=30), fecha_vencimiento=ahora + timedelta(days=335))
        self.superadmin = User.objects.create_superuser('raiz_l3b', 'r@example.com', 'Clave-prueba-123')

    def estado(self):
        return SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).values(
            'tipo_plan', 'fecha_vencimiento', 'cancelada_en').get()

    def mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]


class AnualNoPasaAMensualTests(Base):
    def test_clean_rechaza_anual_vigente_a_mensual(self):
        self.suscripcion.tipo_plan = 'mensual'
        with self.assertRaisesMessage(ValidationError, MENSAJE):
            self.suscripcion.full_clean()

    def test_save_rechaza_anual_vigente_a_mensual_y_no_cambia_nada(self):
        antes = self.estado()
        self.suscripcion.tipo_plan = 'mensual'
        with self.assertRaisesMessage(ValidationError, MENSAJE):
            self.suscripcion.save()
        self.assertEqual(self.estado(), antes)

    def test_una_anual_vencida_si_puede_pasar_a_mensual(self):
        SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).update(
            fecha_vencimiento=timezone.now() - timedelta(days=1))
        self.suscripcion.refresh_from_db()
        self.suscripcion.tipo_plan = 'mensual'
        self.suscripcion.save()
        self.assertEqual(self.estado()['tipo_plan'], 'mensual')

    def test_mensual_a_anual_se_permite(self):
        SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).update(tipo_plan='mensual')
        self.suscripcion.refresh_from_db()
        self.suscripcion.tipo_plan = 'anual'
        self.suscripcion.save()
        self.assertEqual(self.estado()['tipo_plan'], 'anual')

    def test_renovar_sigue_funcionando_y_suma_desde_el_vencimiento(self):
        vence = self.suscripcion.fecha_vencimiento
        self.suscripcion.renovar(tipo_plan='anual')  # anual vigente → solo se renueva como anual (D1)
        self.assertEqual(self.estado()['fecha_vencimiento'], SuscripcionEmpresa.sumar_periodo(vence, 'anual'))

    def test_crud_generico_muestra_el_aviso_y_no_cambia_nada(self):
        self.client.force_login(self.superadmin)
        antes = self.estado()
        url = reverse('saas_editar_registro', args=['empresas', 'suscripcionempresa', self.suscripcion.pk])
        respuesta = self.client.post(url, {'empresa': self.empresa.pk, 'plan': self.plan.pk, 'tipo_plan': 'mensual'})
        self.assertNotEqual(respuesta.status_code, 500)
        self.assertIn(MENSAJE, ' '.join(self.mensajes(respuesta)))
        self.assertEqual(self.estado(), antes)

    def test_admin_de_django_rechaza_el_cambio_con_el_mensaje(self):
        modelo_admin = admin.site._registry[SuscripcionEmpresa]
        request = RequestFactory().post('/')
        request.user = self.superadmin
        Formulario = modelo_admin.get_form(request, self.suscripcion)
        form = Formulario({'empresa': self.empresa.pk, 'plan': self.plan.pk, 'tipo_plan': 'mensual'},
                          instance=self.suscripcion)
        self.assertFalse(form.is_valid())
        self.assertIn(MENSAJE, ' '.join(form.errors.get('tipo_plan', [])))


class CancelarSuscripcionTests(Base):
    def url(self):
        return reverse('saas_cancelar_suscripcion', args=[self.suscripcion.pk])

    def test_get_muestra_la_confirmacion_sin_cancelar(self):
        self.client.force_login(self.superadmin)
        respuesta = self.client.get(self.url())
        self.assertContains(respuesta, 'Confirmar cancelación')
        self.assertIsNone(self.estado()['cancelada_en'])

    def test_post_cancela_y_conserva_el_vencimiento(self):
        self.client.force_login(self.superadmin)
        vence = self.estado()['fecha_vencimiento']
        respuesta = self.client.post(self.url())
        self.assertNotEqual(respuesta.status_code, 500)
        estado = self.estado()
        self.assertIsNotNone(estado['cancelada_en'])
        self.assertEqual(estado['fecha_vencimiento'], vence)
        self.empresa.refresh_from_db()
        self.assertTrue(self.empresa.acceso_activo)

    def test_cancelar_dos_veces_avisa_y_no_cambia_la_fecha(self):
        self.client.force_login(self.superadmin)
        self.client.post(self.url())
        primera = self.estado()['cancelada_en']
        respuesta = self.client.post(self.url())
        self.assertIn('ya estaba cancelada', ' '.join(self.mensajes(respuesta)))
        self.assertEqual(self.estado()['cancelada_en'], primera)

    def test_el_dueno_no_puede_cancelar(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.post(self.url())
        self.assertEqual(respuesta.status_code, 403)
        self.assertIsNone(self.estado()['cancelada_en'])

    def test_una_cancelada_no_se_renueva(self):
        self.suscripcion.cancelar(self.superadmin)
        self.assertFalse(self.suscripcion.puede_renovarse)
        with self.assertRaises(ValidationError):
            self.suscripcion.renovar()

    def test_el_panel_no_renueva_una_cancelada(self):
        SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).update(
            fecha_vencimiento=timezone.now() + timedelta(days=2))
        self.suscripcion.refresh_from_db()
        self.suscripcion.cancelar(self.superadmin)
        vence = self.estado()['fecha_vencimiento']
        self.client.force_login(self.superadmin)
        respuesta = self.client.post(reverse('saas_renovar_suscripcion', args=[self.suscripcion.pk]))
        self.assertIn(SuscripcionEmpresa.MENSAJE_CANCELADA, self.mensajes(respuesta))
        self.assertEqual(self.estado()['fecha_vencimiento'], vence)

    def test_aprobar_un_comprobante_no_renueva_una_cancelada(self):
        self.suscripcion.cancelar(self.superadmin)
        pago = ComprobantePagoSuscripcion.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='anual', monto=Decimal('100'),
            titular='Ana', cedula='0102030405', comprobante='comprobantes/x.png')
        vence = self.estado()['fecha_vencimiento']
        self.client.force_login(self.superadmin)
        respuesta = self.client.post(reverse('saas_aprobar_pago', args=[pago.pk]))
        self.assertIn(SuscripcionEmpresa.MENSAJE_CANCELADA, self.mensajes(respuesta))
        pago.refresh_from_db()
        self.assertEqual(pago.estado, 'pendiente')
        self.assertEqual(self.estado()['fecha_vencimiento'], vence)

    def test_el_dueno_no_puede_pagar_una_cancelada(self):
        self.suscripcion.cancelar(self.superadmin)
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('procesar_pago_saas', args=['stripe', self.plan.pk, 'anual']))
        self.assertIn(SuscripcionEmpresa.MENSAJE_CANCELADA, self.mensajes(respuesta))
        self.assertFalse(PagoSuscripcion.objects.exists())


class PagosRevisadosInmutablesTests(Base):
    def pago(self, estado):
        return PagoSuscripcion.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='anual', pasarela='stripe',
            referencia=f'cs_{estado}', monto=Decimal('100'), estado=estado)

    def comprobante(self, estado):
        return ComprobantePagoSuscripcion.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='anual', monto=Decimal('100'), titular='Ana',
            cedula='0102030405', comprobante=f'comprobantes/{estado}.png', estado=estado)

    def test_pago_confirmado_no_cambia_ni_se_borra(self):
        pago = self.pago('confirmado')
        pago.monto = Decimal('1')
        with self.assertRaises(ValidationError):
            pago.save()
        with self.assertRaises(ValidationError):
            PagoSuscripcion.objects.get(pk=pago.pk).delete()
        self.assertEqual(PagoSuscripcion.objects.get(pk=pago.pk).monto, Decimal('100'))

    def test_guardar_sin_cambios_un_pago_confirmado_no_falla(self):
        # Comparar "100" contra "100.00" o fechas con otra zona horaria no es un cambio real.
        pago = PagoSuscripcion.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='anual', pasarela='stripe', referencia='cs_igual',
            monto=Decimal('100'), estado='confirmado', confirmado_en=timezone.now())
        pago.save()
        self.assertEqual(PagoSuscripcion.objects.get(pk=pago.pk).monto, Decimal('100.00'))

    def test_update_fields_solo_revisa_los_campos_que_se_escriben(self):
        pago = self.pago('confirmado')
        pago.monto = Decimal('1')
        pago.save(update_fields=['estado'])  # no escribe el monto: nada cambia en la base
        self.assertEqual(PagoSuscripcion.objects.get(pk=pago.pk).monto, Decimal('100'))
        with self.assertRaises(ValidationError):
            pago.save(update_fields=['monto'])
        self.assertEqual(PagoSuscripcion.objects.get(pk=pago.pk).monto, Decimal('100'))

    def test_pago_pendiente_se_confirma_una_vez(self):
        pago = self.pago('pendiente')
        pago.estado = 'confirmado'
        pago.id_pago = 'pi_1'
        pago.save()
        self.assertEqual(PagoSuscripcion.objects.get(pk=pago.pk).estado, 'confirmado')

    def test_comprobante_revisado_no_cambia_ni_se_borra(self):
        for estado in ('aprobado', 'rechazado'):
            with self.subTest(estado=estado):
                comprobante = self.comprobante(estado)
                comprobante.estado = 'pendiente'
                with self.assertRaises(ValidationError):
                    comprobante.save()
                with self.assertRaises(ValidationError):
                    ComprobantePagoSuscripcion.objects.get(pk=comprobante.pk).delete()

    def test_crud_generico_no_edita_ni_borra_un_pago_confirmado(self):
        pago = self.pago('confirmado')
        self.client.force_login(self.superadmin)
        url = reverse('saas_editar_registro', args=['empresas', 'pagosuscripcion', pago.pk])
        respuesta = self.client.post(url, {
            'empresa': self.empresa.pk, 'plan': self.plan.pk, 'tipo_plan': 'anual', 'pasarela': 'stripe',
            'referencia': 'cs_confirmado', 'monto': '1.00', 'moneda': 'USD', 'estado': 'confirmado'})
        self.assertNotEqual(respuesta.status_code, 500)
        self.assertEqual(PagoSuscripcion.objects.get(pk=pago.pk).monto, Decimal('100'))
        respuesta = self.client.post(reverse('saas_eliminar_registro', args=['empresas', 'pagosuscripcion', pago.pk]))
        self.assertNotEqual(respuesta.status_code, 500)
        self.assertTrue(PagoSuscripcion.objects.filter(pk=pago.pk).exists())


class CobroNoCambiaAnualVigenteTests(Base):
    """Verificación independiente D1: ningún cobro pasa una anual vigente a mensual a mitad de periodo."""

    def test_renovar_a_mensual_una_anual_vigente_se_rechaza(self):
        antes = self.estado()
        with self.assertRaises(ValidationError) as ctx:
            SuscripcionEmpresa.objects.get(pk=self.suscripcion.pk).renovar(tipo_plan='mensual')
        self.assertIn(SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL, ' '.join(ctx.exception.messages))
        self.assertEqual(self.estado(), antes)

    def test_renovar_a_mensual_una_anual_vencida_si_se_permite(self):
        SuscripcionEmpresa.objects.filter(pk=self.suscripcion.pk).update(
            fecha_vencimiento=timezone.now() - timedelta(days=1))
        SuscripcionEmpresa.objects.get(pk=self.suscripcion.pk).renovar(tipo_plan='mensual')
        self.assertEqual(self.estado()['tipo_plan'], 'mensual')

    def test_aprobar_un_comprobante_mensual_no_cambia_la_anual_vigente(self):
        pago = ComprobantePagoSuscripcion.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='mensual', monto=Decimal('10'),
            titular='Ana', cedula='0102030405', comprobante='comprobantes/m.png')
        antes = self.estado()
        self.client.force_login(self.superadmin)
        respuesta = self.client.post(reverse('saas_aprobar_pago', args=[pago.pk]))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL, self.mensajes(respuesta))
        self.assertEqual(self.estado(), antes)
        pago.refresh_from_db()
        self.assertEqual(pago.estado, 'pendiente')

    def test_el_dueno_no_puede_reportar_ni_pagar_mensual_con_anual_vigente(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.dueno)
        png = SimpleUploadedFile('c.png', b'\x89PNG\r\n\x1a\n' + b'0' * 64, content_type='image/png')
        respuesta = self.client.post(reverse('reportar_transferencia'), {
            'metodo': 'transferencia', 'plan_id': str(self.plan.pk), 'tipo_plan': 'mensual', 'comprobante': png})
        self.assertIn(SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL, self.mensajes(respuesta))
        self.assertFalse(ComprobantePagoSuscripcion.objects.exists())
        respuesta = self.client.get(reverse('procesar_pago_saas', args=['stripe', self.plan.pk, 'mensual']))
        self.assertIn(SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL, self.mensajes(respuesta))
        self.assertFalse(PagoSuscripcion.objects.exists())


class EvidenciaDelComprobanteTests(Base):
    """D2: los datos del archivo de un comprobante revisado tampoco cambian."""

    def test_sha256_y_tamano_de_un_comprobante_revisado_no_cambian(self):
        pago = ComprobantePagoSuscripcion.objects.create(
            empresa=self.empresa, plan=self.plan, tipo_plan='anual', monto=Decimal('100'), titular='Ana',
            cedula='0102030405', comprobante='comprobantes/r.png', estado='rechazado')
        for campo, valor in (('sha256', 'f' * 64), ('tamano', 123)):
            with self.subTest(campo=campo):
                pago.refresh_from_db()
                setattr(pago, campo, valor)
                with self.assertRaises(ValidationError):
                    pago.save()
