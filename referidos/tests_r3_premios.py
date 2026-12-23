"""Referidos R3 (S8, S10): `procesar_premios` (liberación, recordatorios, vencimientos) y su respaldo perezoso."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from clientes.models import CuentaCliente
from cupones import servicio as cupones
from cupones.models import Cupon
from empresas.correos import renderizar
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from ventas.models import RegistroAuditoria

from . import premios, servicio
from .configuracion import cambiar_estado, guardar_configuracion
from .models import Referido
from .tests_r1b import CLAVE, cedula_valida

ENVIO = 'referidos.premios.enviar_transaccional'


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.empresa, self.dueno = crear_empresa_con_dueno('r3pre-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('r3pre-b')
        self.contador = 0
        self.referidor = self.cuenta('Rita Referidora')
        self.otra_cuenta = self.cuenta('Olga Otra', self.otra)

    def cuenta(self, nombre, empresa=None, verificada=True):
        self.contador += 1
        empresa = empresa or self.empresa
        cuenta = crear_cuenta(empresa, nombre, f'09933{self.contador:05d}', f'q{self.contador}-{empresa.slug}@example.com',
                              CLAVE, cedula=cedula_valida(f'03{self.contador:07d}'))
        if verificada:
            CuentaCliente.objects.filter(pk=cuenta.pk).update(email_verificado_en=timezone.now())
            cuenta.refresh_from_db()
        return cuenta

    def programa(self, dias_liberacion=2, cantidad=1):
        guardar_configuracion(self.empresa, [
            {'nombre': 'Bronce', 'evento': 'verificacion', 'cantidad': cantidad, 'tipo_premio': 'descuento_fijo',
             'valor': '5', 'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': []}],
            parametros={'referidos_por_dia': 50, 'dias_liberacion': dias_liberacion})
        cambiar_estado(self.empresa, 'activar')

    def referido_verificado(self, hace_dias, referidor=None):
        referidor = referidor or self.referidor
        referido = servicio.registrar_referido(referidor.empresa, referidor, self.cuenta('Beto', referidor.empresa),
                                               'invitacion')
        Referido.objects.filter(pk=referido.pk).update(verificado_en=timezone.now() - timedelta(days=hace_dias))
        return referido

    def premio(self, cuenta=None, dias=30, origen='referido', **extra):
        """Cupón disponible; `extra` pisa columnas (creado_en, vence_en, ...) sin pasar por el servicio."""
        cuenta = cuenta or self.referidor
        cupon, _ = cupones.emitir(cuenta.empresa, cuenta, origen=origen, descripcion='Descuento de $5',
                                  tipo='descuento_fijo', valor=Decimal('5'), dias=dias)
        if extra:
            Cupon.objects.filter(pk=cupon.pk).update(**extra)
            cupon.refresh_from_db()
        return cupon

    def vigencia(self, cupon, creado_hace, vence_en):
        """Un cupón de `creado_hace` días de vida que vence dentro de `vence_en` días."""
        ahora = timezone.now()
        Cupon.objects.filter(pk=cupon.pk).update(creado_en=ahora - timedelta(days=creado_hace),
                                                 vence_en=ahora + timedelta(days=vence_en))
        cupon.refresh_from_db()
        return cupon

    def auditoria(self, accion):
        return RegistroAuditoria.objects.filter(accion=accion)


class VencimientoTests(Base):
    def test_marca_vencidos_solo_los_disponibles_pasados_de_su_empresa(self):
        pasado = timezone.now() - timedelta(hours=1)
        vencido = self.premio(vence_en=pasado)
        vigente = self.premio()
        canjeado = self.premio(vence_en=pasado, estado='canjeado')
        ajeno = self.premio(self.otra_cuenta, vence_en=pasado)
        resultado = premios.procesar_empresa(self.empresa)
        self.assertEqual(resultado['vencidos'], 1)
        for cupon, estado in ((vencido, 'vencido'), (vigente, 'disponible'), (canjeado, 'canjeado'),
                              (ajeno, 'disponible')):
            cupon.refresh_from_db()
            self.assertEqual(cupon.estado, estado)
        registro = self.auditoria('cupon_vencido').get()
        self.assertEqual((registro.empresa, registro.objeto_id), (self.empresa, vencido.pk))
        self.assertNotIn(vencido.token, str(registro.datos) + registro.descripcion)

    def test_repetirlo_no_cambia_nada(self):
        self.premio(vence_en=timezone.now() - timedelta(hours=1))
        premios.procesar_empresa(self.empresa)
        segunda = premios.procesar_empresa(self.empresa)
        self.assertEqual(segunda['vencidos'], 0)
        self.assertEqual(self.auditoria('cupon_vencido').count(), 1)

    def test_un_cupon_vencido_ya_no_se_canjea_en_caja(self):
        cupon = self.premio(vence_en=timezone.now() - timedelta(hours=1))
        premios.procesar_empresa(self.empresa)
        with self.assertRaises(cupones.CuponError):
            cupones.canjear_en_caja(self.empresa, cupon.codigo_corto, self.dueno)


class LiberacionTests(Base):
    def test_libera_las_verificaciones_cuyo_plazo_ya_paso_y_no_duplica(self):
        self.programa(dias_liberacion=2)
        self.referido_verificado(hace_dias=3)
        resultado = premios.procesar_empresa(self.empresa)
        self.assertEqual(resultado['liberados'], 1)
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor, origen='referido').count(), 1)
        self.assertEqual(premios.procesar_empresa(self.empresa)['liberados'], 0)
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor, origen='referido').count(), 1)

    def test_no_libera_antes_del_plazo(self):
        self.programa(dias_liberacion=2)
        self.referido_verificado(hace_dias=1)
        self.assertEqual(premios.procesar_empresa(self.empresa)['liberados'], 0)
        self.assertFalse(Cupon.objects.exists())

    def test_no_cuenta_referidos_en_revision_ni_rechazados(self):
        self.programa(dias_liberacion=0)
        for estado in ('en_revision', 'rechazado'):
            referido = self.referido_verificado(hace_dias=5)
            Referido.objects.filter(pk=referido.pk).update(estado=estado)
        self.assertEqual(premios.procesar_empresa(self.empresa)['liberados'], 0)

    def test_con_el_programa_pausado_no_emite(self):
        self.programa(dias_liberacion=0)
        self.referido_verificado(hace_dias=5)
        cambiar_estado(self.empresa, 'pausar')
        self.assertEqual(premios.procesar_empresa(self.empresa)['liberados'], 0)
        self.assertFalse(Cupon.objects.exists())

    def test_no_toca_a_otra_empresa(self):
        self.programa(dias_liberacion=0)
        self.referido_verificado(hace_dias=5)
        premios.procesar_empresa(self.otra)
        self.assertFalse(Cupon.objects.exists())


class RecordatorioTests(Base):
    def procesar(self, devuelve=True):
        with mock.patch(ENVIO, return_value=devuelve) as envio:
            resultado = premios.procesar_empresa(self.empresa)
        return resultado, envio

    def test_no_recuerda_un_premio_recien_ganado(self):
        self.vigencia(self.premio(), creado_hace=1, vence_en=29)
        resultado, envio = self.procesar()
        self.assertEqual(resultado['recordatorios'], 0)
        envio.assert_not_called()

    def test_manda_a_lo_sumo_dos_recordatorios_por_premio(self):
        cupon = self.vigencia(self.premio(), creado_hace=20, vence_en=10)  # le queda 1/3: toca el primero
        resultado, envio = self.procesar()
        self.assertEqual(resultado['recordatorios'], 1)
        clave, destinatario, contexto = envio.call_args.args
        self.assertEqual((clave, destinatario), ('recordatorio_premio', self.referidor.email))
        self.assertEqual(contexto['nombre'], 'Rita')
        self.assertEqual(contexto['tienda'], self.empresa.nombre)
        self.assertIn('Descuento de $5', contexto['premio'])
        cupon.refresh_from_db()
        self.assertEqual(cupon.recordatorios_enviados, 1)
        # Enseguida no hay otro (espera entre recordatorios).
        self.assertEqual(self.procesar()[0]['recordatorios'], 0)
        # Cuando queda poco y pasó la espera, sale el segundo; el tercero nunca.
        self.vigencia(cupon, creado_hace=27, vence_en=3)
        Cupon.objects.filter(pk=cupon.pk).update(ultimo_recordatorio_en=timezone.now() - timedelta(days=1))
        self.assertEqual(self.procesar()[0]['recordatorios'], 1)
        Cupon.objects.filter(pk=cupon.pk).update(ultimo_recordatorio_en=timezone.now() - timedelta(days=1))
        resultado, envio = self.procesar()
        self.assertEqual(resultado['recordatorios'], 0)
        envio.assert_not_called()
        cupon.refresh_from_db()
        self.assertEqual(cupon.recordatorios_enviados, 2)
        self.assertEqual(self.auditoria('premio_recordatorio').count(), 2)

    def test_la_auditoria_no_lleva_codigos_ni_correo(self):
        cupon = self.vigencia(self.premio(), creado_hace=20, vence_en=10)
        self.procesar()
        registro = self.auditoria('premio_recordatorio').get()
        texto = f'{registro.descripcion} {registro.datos}'
        for secreto in (cupon.token, cupon.codigo_corto, self.referidor.email):
            self.assertNotIn(secreto, texto)

    def test_solo_a_cuentas_con_correo_verificado_y_activas(self):
        sin_verificar = self.cuenta('Sin Verificar', verificada=False)
        inactiva = self.cuenta('Inactiva')
        CuentaCliente.objects.filter(pk=inactiva.pk).update(activa=False)
        for cuenta in (sin_verificar, inactiva):
            self.vigencia(self.premio(cuenta), creado_hace=20, vence_en=10)
        resultado, envio = self.procesar()
        self.assertEqual(resultado['recordatorios'], 0)
        envio.assert_not_called()

    def test_no_recuerda_premios_canjeados_vencidos_anulados_manuales_ni_de_otra_empresa(self):
        for extra in ({'estado': 'canjeado'}, {'estado': 'anulado'}):
            cupon = self.premio()
            Cupon.objects.filter(pk=cupon.pk).update(**extra)
            self.vigencia(cupon, creado_hace=20, vence_en=10)
        self.vigencia(self.premio(origen='manual'), creado_hace=20, vence_en=10)
        self.vigencia(self.premio(), creado_hace=40, vence_en=-1)  # ya venció
        self.vigencia(self.premio(self.otra_cuenta), creado_hace=20, vence_en=10)
        resultado, envio = self.procesar()
        self.assertEqual(resultado['recordatorios'], 0)
        envio.assert_not_called()

    def test_un_envio_fallido_no_gasta_un_recordatorio_ni_rompe(self):
        cupon = self.vigencia(self.premio(), creado_hace=20, vence_en=10)
        resultado, _ = self.procesar(devuelve=False)
        self.assertEqual(resultado['recordatorios'], 0)
        cupon.refresh_from_db()
        self.assertEqual(cupon.recordatorios_enviados, 0)
        self.assertIsNone(cupon.ultimo_recordatorio_en)
        self.assertEqual(self.procesar()[0]['recordatorios'], 1)  # se reintenta en la próxima corrida

    def test_una_excepcion_al_enviar_tampoco_rompe_ni_gasta_el_recordatorio(self):
        cupon = self.vigencia(self.premio(), creado_hace=20, vence_en=10)
        with mock.patch(ENVIO, side_effect=RuntimeError('SMTP caído')):
            resultado = premios.procesar_empresa(self.empresa)
        self.assertEqual(resultado['recordatorios'], 0)
        cupon.refresh_from_db()
        self.assertEqual(cupon.recordatorios_enviados, 0)

    def test_la_plantilla_por_defecto_se_renderiza_sin_variables_sueltas(self):
        asunto, texto, html = renderizar('recordatorio_premio', {
            'nombre': 'Rita', 'tienda': 'Mi Tienda', 'premio': 'Descuento de $5', 'formas_canje': premios.FORMAS_CANJE,
            'vence': '31/12/2026', 'boton_url': 'https://tienda.example/tienda/mi-tienda/mi-cuenta/'})
        for pieza in (asunto, texto, html):
            self.assertNotIn('{', pieza)
        self.assertIn('Mi Tienda', asunto)
        self.assertIn('31/12/2026', texto)


class ComandoTests(Base):
    def correr(self, *args):
        salida, errores = StringIO(), StringIO()
        call_command('procesar_premios', *args, stdout=salida, stderr=errores)
        return salida.getvalue() + errores.getvalue()

    def test_procesa_todas_las_empresas_con_el_modulo_y_es_idempotente(self):
        self.programa(dias_liberacion=0)
        self.referido_verificado(hace_dias=1)
        self.premio(self.otra_cuenta, vence_en=timezone.now() - timedelta(hours=1))
        primera = self.correr()
        self.assertIn(self.empresa.slug, primera)
        self.assertEqual(Cupon.objects.filter(estado='vencido').count(), 1)
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor, origen='referido').count(), 1)
        self.correr()
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor, origen='referido').count(), 1)
        self.assertEqual(self.auditoria('cupon_vencido').count(), 1)

    def test_con_empresa_solo_procesa_esa_y_un_slug_desconocido_falla_claro(self):
        vencido_ajeno = self.premio(self.otra_cuenta, vence_en=timezone.now() - timedelta(hours=1))
        self.correr('--empresa', self.empresa.slug)
        vencido_ajeno.refresh_from_db()
        self.assertEqual(vencido_ajeno.estado, 'disponible')
        with self.assertRaises(CommandError):
            self.correr('--empresa', 'no-existe')

    def test_una_empresa_sin_el_modulo_se_omite(self):
        plan = plan_con_modulos('ventas', nombre='Sin referidos r3 cmd')
        sin, _ = crear_empresa_con_dueno('r3pre-sin', plan=plan)
        cuenta = self.cuenta('Sin Modulo', sin)
        cupon = self.premio(cuenta, vence_en=timezone.now() - timedelta(hours=1))
        self.correr()
        cupon.refresh_from_db()
        self.assertEqual(cupon.estado, 'disponible')

    def test_una_empresa_que_falla_no_detiene_a_las_demas(self):
        vencido = self.premio(vence_en=timezone.now() - timedelta(hours=1))
        original = premios.procesar_empresa

        def falla_en_otra(empresa, *args, **kwargs):
            if empresa.pk == self.otra.pk:
                raise RuntimeError('falló')
            return original(empresa, *args, **kwargs)
        with mock.patch.object(premios, 'procesar_empresa', side_effect=falla_en_otra):
            salida = self.correr()
        vencido.refresh_from_db()
        self.assertEqual(vencido.estado, 'vencido')
        self.assertIn(self.otra.slug, salida)


class RespaldoPerezosoTests(Base):
    def abrir(self):
        self.client.force_login(self.dueno)
        return self.client.get(reverse('programa_referidos'))

    def test_al_abrir_el_programa_procesa_una_vez_por_hora_por_empresa(self):
        vencido = self.premio(vence_en=timezone.now() - timedelta(hours=1))
        self.assertEqual(self.abrir().status_code, 200)
        vencido.refresh_from_db()
        self.assertEqual(vencido.estado, 'vencido')
        otro = self.premio(vence_en=timezone.now() - timedelta(hours=1))
        self.abrir()
        otro.refresh_from_db()
        self.assertEqual(otro.estado, 'disponible')  # dentro de la hora no se vuelve a procesar
        cache.clear()
        self.abrir()
        otro.refresh_from_db()
        self.assertEqual(otro.estado, 'vencido')

    def test_la_hora_es_por_empresa(self):
        ajeno = self.premio(self.otra_cuenta, vence_en=timezone.now() - timedelta(hours=1))
        self.abrir()  # abre la empresa A: la B no se procesa
        ajeno.refresh_from_db()
        self.assertEqual(ajeno.estado, 'disponible')

    def test_un_fallo_del_proceso_no_rompe_la_pantalla(self):
        with mock.patch.object(premios, 'procesar_empresa', side_effect=RuntimeError('boom')):
            self.assertEqual(self.abrir().status_code, 200)

    def test_la_pantalla_sigue_igual_para_el_dueno(self):
        respuesta = self.abrir()
        self.assertContains(respuesta, 'Programa de referidos')
        self.assertContains(respuesta, 'Guardar programa')
