"""Referidos R3 (S8, S12): cola de revisión manual del dueño. Aprobar cuenta y evalúa; rechazar es definitivo."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from cupones.models import Cupon
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from productos.models import Producto
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
from ventas.models import RegistroAuditoria

from . import servicio
from .configuracion import cambiar_estado, guardar_configuracion
from .models import Referido
from .tests_r1b import CLAVE, cedula_valida


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('r3rev-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('r3rev-b')
        self.contador = 0
        self.referidor = self.cuenta('Rita Referidora')
        self.client.force_login(self.dueno)

    def cuenta(self, nombre, empresa=None):
        self.contador += 1
        empresa = empresa or self.empresa
        return crear_cuenta(empresa, nombre, f'09922{self.contador:05d}', f'p{self.contador}-{empresa.slug}@example.com',
                            CLAVE, cedula=cedula_valida(f'02{self.contador:07d}'))

    def en_revision(self, referidor=None, nombre='Beto Referido', motivo='Superó el límite de referidos por día.',
                    verificado=False, estado='en_revision', revisado=False):
        referidor = referidor or self.referidor
        referido = Referido.objects.create(
            empresa=referidor.empresa, referidor=referidor, referido=self.cuenta(nombre, referidor.empresa),
            origen='invitacion', estado=estado, motivo=motivo,
            verificado_en=timezone.now() - timedelta(days=5) if verificado else None,
            revisado_en=timezone.now() if revisado else None)
        return referido

    def programa_activo(self):
        guardar_configuracion(self.empresa, [
            {'nombre': 'Bronce', 'evento': 'verificacion', 'cantidad': 1, 'tipo_premio': 'descuento_fijo',
             'valor': '5', 'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': []}],
            parametros={'referidos_por_dia': 50, 'dias_liberacion': 0})
        cambiar_estado(self.empresa, 'activar')

    def resolver(self, referido, accion):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse('resolver_referido', args=[referido.pk]), {'accion': accion})

    def mensajes(self, respuesta):
        if respuesta.context is not None and 'messages' in respuesta.context:
            return [str(m) for m in respuesta.context['messages']]
        return [str(m) for m in respuesta.wsgi_request._messages._queued_messages]

    def auditoria(self, accion):
        return RegistroAuditoria.objects.filter(accion=accion)

    def empleado(self, nombre, permisos):
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre=f'Cargo {nombre}', permisos_detallados=permisos)
        for codigo in permisos:
            cargo.modulos_permitidos.add(ModuloSaaS.objects.get_or_create(codigo=codigo, defaults={'nombre': codigo})[0])
        usuario = User.objects.create_user(nombre, password=CLAVE)
        UserProfile.objects.update_or_create(user=usuario, defaults={'empresa': self.empresa, 'rol': 'employee',
                                                                      'cargo': cargo})
        return usuario


class ColaTests(Base):
    def test_lista_solo_los_en_revision_de_la_empresa_con_su_motivo(self):
        pendiente = self.en_revision(nombre='Beto Pendiente')
        self.en_revision(nombre='Valeria Valida', estado='valido', motivo='')
        self.en_revision(nombre='Rosa Rechazada', estado='rechazado')
        ajeno = self.en_revision(referidor=self.cuenta('Otra Referidora', self.otra), nombre='Ajeno Secreto')
        respuesta = self.client.get(reverse('revision_referidos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual([r.pk for r in respuesta.context['pendientes']], [pendiente.pk])
        self.assertContains(respuesta, 'Beto Pendiente')
        self.assertContains(respuesta, 'Superó el límite de referidos por día.')
        self.assertContains(respuesta, 'Rita Referidora')
        self.assertNotContains(respuesta, 'Valeria Valida')
        self.assertNotContains(respuesta, 'Ajeno Secreto')
        self.assertNotContains(respuesta, ajeno.referido.email)

    def test_no_muestra_cedula_ni_correo_de_los_clientes(self):
        pendiente = self.en_revision()
        respuesta = self.client.get(reverse('revision_referidos'))
        self.assertNotContains(respuesta, pendiente.referido.cedula)
        self.assertNotContains(respuesta, pendiente.referido.email)

    def test_sin_pendientes_lo_dice_con_claridad(self):
        self.assertContains(self.client.get(reverse('revision_referidos')), 'No hay referidos por revisar.')

    def test_el_historial_muestra_lo_ya_resuelto_de_la_empresa(self):
        self.en_revision(nombre='Rosa Rechazada', estado='rechazado', revisado=True)
        self.en_revision(nombre='Aldo Aprobado', estado='valido', revisado=True)
        self.en_revision(referidor=self.cuenta('Otra Referidora', self.otra), nombre='Ajeno Revisado',
                         estado='rechazado', revisado=True)
        respuesta = self.client.get(reverse('revision_referidos'))
        self.assertContains(respuesta, 'Rosa Rechazada')
        self.assertContains(respuesta, 'Rechazado')
        self.assertContains(respuesta, 'Aprobado')
        self.assertNotContains(respuesta, 'Ajeno Revisado')


class ResolverTests(Base):
    def test_aprobar_lo_hace_contar_audita_y_evalua_el_premio(self):
        self.programa_activo()
        referido = self.en_revision(verificado=True)
        respuesta = self.resolver(referido, 'aprobar')
        self.assertRedirects(respuesta, reverse('revision_referidos'))
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'valido')
        self.assertEqual(referido.revisado_por, self.dueno)
        self.assertIsNotNone(referido.revisado_en)
        self.assertEqual(referido.motivo, 'Superó el límite de referidos por día.')  # el historial se conserva
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor, origen='referido').count(), 1)
        registro = self.auditoria('referido_aprobado').get()
        self.assertEqual(registro.empresa, self.empresa)
        self.assertEqual(registro.usuario, self.dueno)
        self.assertEqual(registro.objeto_id, referido.pk)
        self.assertNotIn(referido.referido.email, str(registro.datos))
        self.assertIn('aprobado', ' '.join(self.mensajes(respuesta)).lower())

    def test_aprobar_dos_veces_no_duplica_ni_cambia_nada(self):
        self.programa_activo()
        referido = self.en_revision(verificado=True)
        self.resolver(referido, 'aprobar')
        segunda = self.resolver(referido, 'aprobar')
        self.assertIn('Este referido ya fue revisado.', self.mensajes(segunda))
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor).count(), 1)
        self.assertEqual(self.auditoria('referido_aprobado').count(), 1)

    def test_aprobar_sin_programa_activo_cuenta_pero_no_emite(self):
        referido = self.en_revision(verificado=True)
        self.resolver(referido, 'aprobar')
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'valido')
        self.assertFalse(Cupon.objects.exists())

    def test_rechazar_es_definitivo_y_conserva_la_fila(self):
        self.programa_activo()
        referido = self.en_revision(verificado=True)
        respuesta = self.resolver(referido, 'rechazar')
        self.assertRedirects(respuesta, reverse('revision_referidos'))
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'rechazado')
        self.assertEqual(referido.revisado_por, self.dueno)
        self.assertEqual(referido.motivo, 'Superó el límite de referidos por día.')
        self.assertTrue(Referido.objects.filter(pk=referido.pk).exists())
        self.assertEqual(self.auditoria('referido_rechazado').get().objeto_id, referido.pk)
        # Definitivo: ni aprobarlo después ni rechazarlo otra vez cambia algo.
        despues = self.resolver(referido, 'aprobar')
        self.assertIn('Este referido ya fue revisado.', self.mensajes(despues))
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'rechazado')
        self.assertFalse(Cupon.objects.exists())
        self.assertFalse(self.auditoria('referido_aprobado').exists())

    def test_rechazar_nunca_bloquea_a_los_clientes(self):
        self.programa_activo()
        referido = self.en_revision()
        self.resolver(referido, 'rechazar')
        for cuenta in (self.referidor, referido.referido):
            cuenta.refresh_from_db()
            self.assertTrue(cuenta.activa)
        # El referidor puede seguir refiriendo a otra persona.
        nuevo = servicio.registrar_referido(self.empresa, self.referidor, self.cuenta('Nueva Persona'), 'invitacion')
        self.assertEqual(nuevo.estado, 'valido')

    def test_accion_invalida_no_cambia_nada(self):
        referido = self.en_revision()
        respuesta = self.resolver(referido, 'borrar')
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(self.mensajes(respuesta))
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'en_revision')
        self.assertFalse(RegistroAuditoria.objects.filter(accion__startswith='referido_ap').exists())

    def test_un_referido_valido_no_se_puede_rechazar_desde_aqui(self):
        valido = self.en_revision(estado='valido')
        respuesta = self.resolver(valido, 'rechazar')
        self.assertIn('Este referido ya fue revisado.', self.mensajes(respuesta))
        valido.refresh_from_db()
        self.assertEqual(valido.estado, 'valido')


class AislamientoYPermisosTests(Base):
    def test_otro_dueno_no_puede_resolver_un_referido_ajeno(self):
        ajeno = self.en_revision()
        self.client.force_login(self.dueno_otra)
        respuesta = self.resolver(ajeno, 'aprobar')
        self.assertIn('No encontramos ese referido en esta tienda.', self.mensajes(respuesta))
        ajeno.refresh_from_db()
        self.assertEqual(ajeno.estado, 'en_revision')
        self.assertFalse(self.auditoria('referido_aprobado').exists())

    def test_empleado_con_referidos_editar_puede_revisar(self):
        self.client.force_login(self.empleado('editor', {'referidos': ['ver', 'editar']}))
        referido = self.en_revision()
        self.assertEqual(self.client.get(reverse('revision_referidos')).status_code, 200)
        self.assertEqual(self.resolver(referido, 'rechazar').status_code, 302)
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'rechazado')

    def test_empleado_con_referidos_solo_ver_no_entra_ni_resuelve(self):
        self.client.force_login(self.empleado('lector', {'referidos': ['ver']}))
        referido = self.en_revision()
        self.assertEqual(self.client.get(reverse('revision_referidos')).status_code, 403)
        self.assertEqual(self.resolver(referido, 'aprobar').status_code, 403)
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'en_revision')

    def test_el_cajero_con_solo_ventas_no_entra(self):
        self.client.force_login(self.empleado('cajero', {'ventas': ['ver', 'crear']}))
        referido = self.en_revision()
        self.assertIn(self.client.get(reverse('revision_referidos')).status_code, (302, 403))
        self.assertIn(self.resolver(referido, 'aprobar').status_code, (302, 403))
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'en_revision')

    def test_plan_sin_referidos_bloquea_la_cola(self):
        plan = plan_con_modulos('ventas', 'clientes', nombre='Sin referidos r3')
        empresa, dueno = crear_empresa_con_dueno('r3rev-sin', plan=plan)
        self.client.force_login(dueno)
        self.assertEqual(self.client.get(reverse('revision_referidos')).status_code, 302)

    def test_metodos_y_sesion(self):
        referido = self.en_revision()
        self.assertEqual(self.client.get(reverse('resolver_referido', args=[referido.pk])).status_code, 405)
        self.assertEqual(self.client.post(reverse('revision_referidos')).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('revision_referidos')).status_code, 302)
        self.assertEqual(self.resolver(referido, 'aprobar').status_code, 302)
        referido.refresh_from_db()
        self.assertEqual(referido.estado, 'en_revision')


class AntifraudeSigueIgualTests(Base):
    """PRESERVE: el alta sigue mandando a revisión (R1b) y lo que está en revisión no cuenta."""

    def test_un_referido_en_revision_no_cuenta_para_el_premio(self):
        self.programa_activo()
        self.en_revision(verificado=True)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertFalse(Cupon.objects.exists())

    def test_el_limite_por_dia_sigue_mandando_a_revision(self):
        guardar_configuracion(self.empresa, [
            {'nombre': 'Bronce', 'evento': 'verificacion', 'cantidad': 1, 'tipo_premio': 'descuento_fijo',
             'valor': '5', 'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': []}],
            parametros={'referidos_por_dia': 1})
        servicio.registrar_referido(self.empresa, self.referidor, self.cuenta('Uno'), 'invitacion')
        segundo = servicio.registrar_referido(self.empresa, self.referidor, self.cuenta('Dos'), 'invitacion')
        self.assertEqual(segundo.estado, 'en_revision')
