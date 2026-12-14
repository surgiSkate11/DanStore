"""Horarios de atención (3.10.2, S16 y S17): modelo, ayudantes de consulta y sección de "Mi Perfil"."""
from datetime import datetime, time, timezone as dt_timezone

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from empresas.models import HorarioAtencion
from empresas.testing import crear_empresa_con_dueno
from usuarios.models import UserProfile

CLAVE = 'Clave-prueba-123'

# 2026-11-21 es sábado: el lunes es el 23 y el domingo el 22.
LUNES = datetime(2026, 11, 23)
DOMINGO = datetime(2026, 11, 22)


def _local(dia, hora, minuto=0):
    """Datetime ingenuo (hora local de Guayaquil) del día indicado."""
    return dia.replace(hour=hora, minute=minuto)


def _post_horarios(**cambios):
    """POST de la sección "Horarios de atención": 7 días abiertos de 08:00 a 18:00.

    `cambios` usa claves como d3_abierto=False, d3_apertura='09:00', d3_cierre='17:00'.
    """
    datos = {'guardar_horarios': '1'}
    for dia in range(7):
        abierto = cambios.get(f'd{dia}_abierto', True)
        if abierto:
            datos[f'h{dia}-abierto'] = 'on'
        datos[f'h{dia}-apertura'] = cambios.get(f'd{dia}_apertura', '08:00')
        datos[f'h{dia}-cierre'] = cambios.get(f'd{dia}_cierre', '18:00')
    return datos


def _horas(empresa):
    """{dia: (abierto, apertura, cierre)} tal como está guardado."""
    return {
        h.dia_semana: (h.abierto, h.apertura, h.cierre)
        for h in HorarioAtencion.objects.filter(empresa=empresa)
    }


class HorarioPorDefectoTests(TestCase):
    def setUp(self):
        self.empresa, _ = crear_empresa_con_dueno('panaderia')

    def test_los_siete_dias_se_crean_abiertos_de_8_a_18_al_pedirlos(self):
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa).count(), 0)
        semana = HorarioAtencion.semana(self.empresa)
        self.assertEqual([h.dia_semana for h in semana], [0, 1, 2, 3, 4, 5, 6])
        for h in semana:
            self.assertTrue(h.abierto)
            self.assertEqual(h.apertura, time(8, 0))
            self.assertEqual(h.cierre, time(18, 0))
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa).count(), 7)

    def test_pedirlos_otra_vez_no_duplica_ni_pisa_lo_editado(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=2).update(
            abierto=False, apertura=None, cierre=None)
        semana = HorarioAtencion.semana(self.empresa)
        self.assertEqual(len(semana), 7)
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa).count(), 7)
        self.assertFalse(semana[2].abierto)

    def test_completa_solo_los_dias_que_faltan(self):
        HorarioAtencion.objects.create(
            empresa=self.empresa, dia_semana=4, abierto=True, apertura=time(10, 0), cierre=time(14, 0))
        semana = HorarioAtencion.semana(self.empresa)
        self.assertEqual(len(semana), 7)
        self.assertEqual((semana[4].apertura, semana[4].cierre), (time(10, 0), time(14, 0)))
        self.assertEqual((semana[0].apertura, semana[0].cierre), (time(8, 0), time(18, 0)))

    def test_cada_empresa_tiene_sus_propios_horarios(self):
        otra, _ = crear_empresa_con_dueno('ferreteria')
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.semana(otra)
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa).count(), 7)
        self.assertEqual(HorarioAtencion.objects.filter(empresa=otra).count(), 7)

    def test_empresa_y_dia_son_unicos(self):
        HorarioAtencion.semana(self.empresa)
        with self.assertRaises(IntegrityError), transaction.atomic():
            HorarioAtencion.objects.create(
                empresa=self.empresa, dia_semana=0, abierto=True,
                apertura=time(9, 0), cierre=time(10, 0))


class HorarioValidacionTests(TestCase):
    def setUp(self):
        self.empresa, _ = crear_empresa_con_dueno('panaderia')

    def _horario(self, **campos):
        base = dict(empresa=self.empresa, dia_semana=0, abierto=True,
                    apertura=time(8, 0), cierre=time(18, 0))
        base.update(campos)
        return HorarioAtencion(**base)

    def test_cierre_igual_o_anterior_a_la_apertura_se_rechaza(self):
        for apertura, cierre in [(time(8, 0), time(8, 0)), (time(18, 0), time(8, 0)),
                                 (time(20, 0), time(2, 0))]:
            with self.subTest(apertura=apertura, cierre=cierre):
                with self.assertRaises(ValidationError) as ctx:
                    self._horario(apertura=apertura, cierre=cierre).full_clean()
                self.assertIn('cierre', ctx.exception.message_dict)
                self.assertEqual(
                    ctx.exception.message_dict['cierre'],
                    ['La hora de cierre debe ser posterior a la de apertura.'])

    def test_abierto_sin_horas_se_rechaza(self):
        with self.assertRaises(ValidationError) as ctx:
            self._horario(apertura=None, cierre=None).full_clean()
        self.assertEqual(ctx.exception.message_dict['apertura'], ['Indica la hora de apertura.'])
        self.assertEqual(ctx.exception.message_dict['cierre'], ['Indica la hora de cierre.'])

    def test_abierto_con_solo_una_hora_se_rechaza(self):
        with self.assertRaises(ValidationError) as ctx:
            self._horario(cierre=None).full_clean()
        self.assertEqual(list(ctx.exception.message_dict), ['cierre'])

    def test_cerrado_sin_horas_es_valido(self):
        self._horario(abierto=False, apertura=None, cierre=None).full_clean()

    def test_cerrado_no_valida_las_horas(self):
        self._horario(abierto=False, apertura=time(18, 0), cierre=time(8, 0)).full_clean()

    def test_horario_valido_pasa(self):
        self._horario().full_clean()


class EstaAbiertoTests(TestCase):
    def setUp(self):
        self.empresa, _ = crear_empresa_con_dueno('panaderia')

    def test_dentro_del_horario_esta_abierto(self):
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, _local(LUNES, 12, 30)))

    def test_antes_de_abrir_esta_cerrado(self):
        self.assertFalse(HorarioAtencion.esta_abierto(self.empresa, _local(LUNES, 7, 59)))

    def test_a_la_hora_de_apertura_esta_abierto(self):
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, _local(LUNES, 8, 0)))

    def test_a_la_hora_exacta_de_cierre_esta_cerrado(self):
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, _local(LUNES, 17, 59)))
        self.assertFalse(HorarioAtencion.esta_abierto(self.empresa, _local(LUNES, 18, 0)))

    def test_dia_cerrado_esta_cerrado_a_cualquier_hora(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=6).update(
            abierto=False, apertura=None, cierre=None)
        self.assertFalse(HorarioAtencion.esta_abierto(self.empresa, _local(DOMINGO, 12)))
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, _local(LUNES, 12)))

    def test_datetime_utc_se_convierte_a_hora_de_guayaquil(self):
        # 12:30 UTC = 07:30 en Guayaquil (UTC-5): todavía cerrado. 13:30 UTC = 08:30: abierto.
        antes = datetime(2026, 11, 23, 12, 30, tzinfo=dt_timezone.utc)
        despues = datetime(2026, 11, 23, 13, 30, tzinfo=dt_timezone.utc)
        self.assertFalse(HorarioAtencion.esta_abierto(self.empresa, antes))
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, despues))

    def test_datetime_utc_cambia_de_dia_al_convertirse(self):
        # Lunes 23 a las 02:00 UTC es domingo 22 a las 21:00 en Guayaquil.
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=6).update(
            abierto=False, apertura=None, cierre=None)
        momento = datetime(2026, 11, 23, 2, 0, tzinfo=dt_timezone.utc)
        self.assertFalse(HorarioAtencion.esta_abierto(self.empresa, momento))

    def test_datetime_con_zona_de_django_se_respeta(self):
        momento = timezone.make_aware(_local(LUNES, 9), timezone.get_current_timezone())
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, momento))

    def test_empresa_sin_horarios_guardados_usa_los_valores_por_defecto_sin_escribir(self):
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, _local(DOMINGO, 9)))
        self.assertFalse(HorarioAtencion.esta_abierto(self.empresa, _local(DOMINGO, 19)))
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa).count(), 0)

    def test_usa_los_horarios_de_su_empresa_y_no_los_de_otra(self):
        otra, _ = crear_empresa_con_dueno('ferreteria')
        HorarioAtencion.semana(otra)
        HorarioAtencion.objects.filter(empresa=otra).update(abierto=False, apertura=None, cierre=None)
        self.assertTrue(HorarioAtencion.esta_abierto(self.empresa, _local(LUNES, 12)))
        self.assertFalse(HorarioAtencion.esta_abierto(otra, _local(LUNES, 12)))


class ResumenSemanaTests(TestCase):
    def setUp(self):
        self.empresa, _ = crear_empresa_con_dueno('panaderia')

    def test_formato_del_resumen_por_defecto(self):
        resumen = HorarioAtencion.resumen_semana(self.empresa)
        self.assertEqual(
            [r['nombre'] for r in resumen],
            ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo'])
        self.assertEqual(resumen[0], {
            'dia': 0, 'nombre': 'Lunes', 'abierto': True, 'apertura': '08:00', 'cierre': '18:00'})
        self.assertEqual(
            [r['dia'] for r in resumen], [0, 1, 2, 3, 4, 5, 6])
        for fila in resumen:
            self.assertEqual(set(fila), {'dia', 'nombre', 'abierto', 'apertura', 'cierre'})

    def test_dia_cerrado_va_sin_horas(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=6).update(
            abierto=False, apertura=None, cierre=None)
        domingo = HorarioAtencion.resumen_semana(self.empresa)[6]
        self.assertEqual(domingo, {
            'dia': 6, 'nombre': 'Domingo', 'abierto': False, 'apertura': None, 'cierre': None})

    def test_el_resumen_es_serializable_a_json_y_no_escribe(self):
        import json
        json.dumps(HorarioAtencion.resumen_semana(self.empresa))
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa).count(), 0)

    def test_refleja_las_horas_editadas(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=1).update(
            apertura=time(9, 5), cierre=time(13, 45))
        martes = HorarioAtencion.resumen_semana(self.empresa)[1]
        self.assertEqual((martes['apertura'], martes['cierre']), ('09:05', '13:45'))


class ValidarEntregaTests(TestCase):
    """Ayudante que T1d llamará desde Venta.clean()."""

    def setUp(self):
        self.empresa, _ = crear_empresa_con_dueno('panaderia')

    def test_hora_dentro_del_horario_no_da_error(self):
        self.assertIsNone(HorarioAtencion.validar_entrega(self.empresa, _local(LUNES, 10)))

    def test_dia_cerrado_dice_que_el_negocio_cierra_ese_dia(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=6).update(
            abierto=False, apertura=None, cierre=None)
        self.assertEqual(
            HorarioAtencion.validar_entrega(self.empresa, _local(DOMINGO, 10)),
            'El negocio está cerrado los domingos.')

    def test_hora_fuera_de_horario_pide_elegir_entre_apertura_y_cierre(self):
        mensaje = 'Elige una hora entre 08:00 y 18:00.'
        self.assertEqual(HorarioAtencion.validar_entrega(self.empresa, _local(LUNES, 7, 30)), mensaje)
        self.assertEqual(HorarioAtencion.validar_entrega(self.empresa, _local(LUNES, 18, 0)), mensaje)
        self.assertEqual(HorarioAtencion.validar_entrega(self.empresa, _local(LUNES, 22)), mensaje)

    def test_el_mensaje_usa_las_horas_de_la_empresa(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=0).update(
            apertura=time(9, 30), cierre=time(13, 0))
        self.assertEqual(
            HorarioAtencion.validar_entrega(self.empresa, _local(LUNES, 8)),
            'Elige una hora entre 09:30 y 13:00.')

    def test_nombres_en_plural_de_los_siete_dias(self):
        esperado = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábados', 'domingos']
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa).update(
            abierto=False, apertura=None, cierre=None)
        for dia, nombre in enumerate(esperado):
            fecha = datetime(2026, 11, 23 + dia, 10)
            self.assertEqual(
                HorarioAtencion.validar_entrega(self.empresa, fecha),
                f'El negocio está cerrado los {nombre}.')

    def test_usa_la_hora_local_para_datetimes_con_zona(self):
        # 02:00 UTC del lunes 23 = domingo 22, 21:00 en Guayaquil: fuera de horario, no "lunes".
        momento = datetime(2026, 11, 23, 2, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(
            HorarioAtencion.validar_entrega(self.empresa, momento),
            'Elige una hora entre 08:00 y 18:00.')


def _crear_empleado(empresa, nombre='empleado_a'):
    user = User.objects.create_user(username=nombre, password=CLAVE, first_name='Ana')
    UserProfile.objects.update_or_create(user=user, defaults={'empresa': empresa, 'rol': 'employee'})
    return user


class HorariosTiendaTests(TestCase):
    """Los horarios de atención se editan en el módulo Tienda online, no en el perfil (tienda T1, S1)."""

    def setUp(self):
        self.empresa_a, self.dueno_a = crear_empresa_con_dueno('empresa-a')
        self.empresa_b, self.dueno_b = crear_empresa_con_dueno('empresa-b')
        self.url = reverse('horarios_tienda')

    def test_el_perfil_ya_no_tiene_los_horarios(self):
        self.client.force_login(self.dueno_a)
        respuesta = self.client.get(reverse('perfil'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'guardar_horarios')
        self.assertNotContains(respuesta, 'h0-abierto')

    def test_sin_el_modulo_tienda_en_el_plan_el_dueno_no_entra(self):
        from empresas.testing import plan_con_modulos
        empresa, dueno = crear_empresa_con_dueno('sin-tienda', plan=plan_con_modulos('ventas', 'productos'))
        HorarioAtencion.semana(empresa)
        antes = _horas(empresa)
        self.client.force_login(dueno)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, _post_horarios(d0_apertura='11:00'))
        self.assertEqual(_horas(empresa), antes)

    # --- el dueño ---

    def test_el_dueno_ve_la_seccion_con_los_siete_dias(self):
        self.client.force_login(self.dueno_a)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Horarios de atención')
        for nombre in ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']:
            self.assertContains(respuesta, nombre)
        for dia in range(7):
            self.assertContains(respuesta, f'name="h{dia}-abierto"')
            self.assertContains(respuesta, f'name="h{dia}-apertura"')
            self.assertContains(respuesta, f'name="h{dia}-cierre"')
        self.assertContains(respuesta, 'name="guardar_horarios"')
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa_a).count(), 7)

    def test_el_dueno_puede_guardar_sus_horarios(self):
        self.client.force_login(self.dueno_a)
        datos = _post_horarios(
            d0_apertura='09:00', d0_cierre='17:30',
            d6_abierto=False, d6_apertura='', d6_cierre='')
        respuesta = self.client.post(self.url, datos)
        self.assertEqual(respuesta.status_code, 302)
        horas = _horas(self.empresa_a)
        self.assertEqual(horas[0], (True, time(9, 0), time(17, 30)))
        self.assertEqual(horas[1], (True, time(8, 0), time(18, 0)))
        self.assertEqual(horas[6], (False, None, None))

    def test_guardar_horarios_confirma_con_un_mensaje(self):
        self.client.force_login(self.dueno_a)
        respuesta = self.client.post(self.url, _post_horarios(), follow=True)
        self.assertContains(respuesta, 'Horarios de atención guardados.')

    def test_horario_invalido_no_guarda_nada_y_muestra_el_error_en_espanol(self):
        self.client.force_login(self.dueno_a)
        HorarioAtencion.semana(self.empresa_a)
        antes = _horas(self.empresa_a)
        datos = _post_horarios(d1_apertura='18:00', d1_cierre='09:00', d2_apertura='09:00', d2_cierre='10:00')
        respuesta = self.client.post(self.url, datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'La hora de cierre debe ser posterior a la de apertura.')
        self.assertEqual(_horas(self.empresa_a), antes)

    def test_abierto_sin_horas_no_guarda_y_pide_las_horas(self):
        self.client.force_login(self.dueno_a)
        HorarioAtencion.semana(self.empresa_a)
        antes = _horas(self.empresa_a)
        respuesta = self.client.post(self.url, _post_horarios(d3_apertura='', d3_cierre=''))
        self.assertContains(respuesta, 'Indica la hora de apertura.')
        self.assertContains(respuesta, 'Indica la hora de cierre.')
        self.assertEqual(_horas(self.empresa_a), antes)

    def test_hora_con_formato_incorrecto_da_error_en_espanol(self):
        self.client.force_login(self.dueno_a)
        respuesta = self.client.post(self.url, _post_horarios(d0_apertura='abc'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Ingresa una hora válida.')

    def test_dia_cerrado_sin_horas_se_guarda(self):
        self.client.force_login(self.dueno_a)
        self.client.post(self.url, _post_horarios(d5_abierto=False, d5_apertura='', d5_cierre=''))
        self.assertEqual(_horas(self.empresa_a)[5], (False, None, None))

    def test_guardar_horarios_no_toca_el_perfil_ni_la_empresa(self):
        self.client.force_login(self.dueno_a)
        datos = _post_horarios()
        datos.update({'first_name': 'Cambiado', 'nombre_empresa': 'Nombre nuevo'})
        self.client.post(self.url, datos)
        self.dueno_a.refresh_from_db()
        self.empresa_a.refresh_from_db()
        self.assertEqual(self.dueno_a.first_name, '')
        self.assertEqual(self.empresa_a.nombre, 'Empresa-A')

    # --- empleados ---

    def test_el_empleado_sin_permiso_de_tienda_no_ve_la_pantalla(self):
        empleado = _crear_empleado(self.empresa_a)
        self.client.force_login(empleado)
        respuesta = self.client.get(self.url)
        self.assertIn(respuesta.status_code, (302, 403))
        self.assertNotContains(respuesta, 'h0-abierto', status_code=respuesta.status_code)

    def test_el_empleado_no_puede_cambiar_los_horarios(self):
        empleado = _crear_empleado(self.empresa_a)
        HorarioAtencion.semana(self.empresa_a)
        antes = _horas(self.empresa_a)
        self.client.force_login(empleado)
        respuesta = self.client.post(self.url, _post_horarios(d0_apertura='11:00', d6_abierto=False))
        self.assertIn(respuesta.status_code, (302, 403))
        self.assertEqual(_horas(self.empresa_a), antes)

    def test_el_empleado_sin_horarios_guardados_no_los_crea_al_enviar(self):
        empleado = _crear_empleado(self.empresa_a)
        self.client.force_login(empleado)
        self.client.post(self.url, _post_horarios(d0_apertura='11:00'))
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa_a).count(), 0)

    def test_el_empleado_no_dispara_el_cambio_del_perfil_con_el_envio_de_horarios(self):
        empleado = _crear_empleado(self.empresa_a)
        self.client.force_login(empleado)
        datos = _post_horarios()
        datos['first_name'] = 'Hackeado'
        self.client.post(self.url, datos)
        empleado.refresh_from_db()
        self.assertEqual(empleado.first_name, 'Ana')

    # --- aislamiento entre empresas ---

    def test_el_dueno_de_a_no_ve_los_horarios_de_b(self):
        HorarioAtencion.semana(self.empresa_b)
        HorarioAtencion.objects.filter(empresa=self.empresa_b, dia_semana=0).update(
            apertura=time(5, 11), cierre=time(23, 47))
        self.client.force_login(self.dueno_a)
        respuesta = self.client.get(self.url)
        self.assertNotContains(respuesta, '05:11')
        self.assertNotContains(respuesta, '23:47')

    def test_el_dueno_de_a_no_puede_modificar_los_horarios_de_b_ni_con_ids_falsos(self):
        semana_b = HorarioAtencion.semana(self.empresa_b)
        antes_b = _horas(self.empresa_b)
        self.client.force_login(self.dueno_a)
        datos = _post_horarios(d0_apertura='10:00', d0_cierre='12:00')
        for h in semana_b:
            datos[f'h{h.dia_semana}-id'] = str(h.pk)
            datos[f'h{h.dia_semana}-empresa'] = str(self.empresa_b.pk)
            datos[f'h{h.dia_semana}-dia_semana'] = str(h.dia_semana)
        datos['empresa'] = str(self.empresa_b.pk)
        datos['empresa_id'] = str(self.empresa_b.pk)
        datos['id'] = str(semana_b[0].pk)
        respuesta = self.client.post(self.url, datos)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(_horas(self.empresa_b), antes_b)
        self.assertEqual(_horas(self.empresa_a)[0], (True, time(10, 0), time(12, 0)))
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.empresa_b).count(), 7)

    def test_empleado_de_b_no_cambia_los_horarios_de_a(self):
        empleado_b = _crear_empleado(self.empresa_b, 'empleado_b')
        HorarioAtencion.semana(self.empresa_a)
        antes_a = _horas(self.empresa_a)
        self.client.force_login(empleado_b)
        self.client.post(self.url, _post_horarios(d0_apertura='12:00'))
        self.assertEqual(_horas(self.empresa_a), antes_a)

    # --- superadmin y preservación ---

    def test_el_superadmin_sin_empresa_carga_el_perfil_sin_la_seccion(self):
        admin = User.objects.create_superuser('super_h', 'h@example.com', CLAVE)
        self.client.force_login(admin)
        respuesta = self.client.get(reverse('perfil'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Horarios de atención')

    def test_el_superadmin_que_envia_horarios_no_da_error_ni_crea_filas(self):
        admin = User.objects.create_superuser('super_h2', 'h2@example.com', CLAVE)
        self.client.force_login(admin)
        respuesta = self.client.post(self.url, _post_horarios())
        self.assertIn(respuesta.status_code, (200, 302))
        self.assertEqual(HorarioAtencion.objects.count(), 0)

    def test_el_perfil_sigue_actualizandose_igual_que_antes(self):
        self.client.force_login(self.dueno_a)
        respuesta = self.client.post(reverse('perfil'), {
            'first_name': 'Laura', 'last_name': 'Pérez', 'username': self.dueno_a.username,
            'email': '', 'nombre_empresa': 'Panadería Laura',
            'nombre_negocio': 'La Espiga', 'negocio_tipo': 'otro', 'descripcion_negocio': 'Pan'})
        self.assertEqual(respuesta.status_code, 302)
        self.dueno_a.refresh_from_db()
        self.empresa_a.refresh_from_db()
        self.dueno_a.profile.refresh_from_db()
        self.assertEqual(self.dueno_a.first_name, 'Laura')
        self.assertEqual(self.empresa_a.nombre, 'Panadería Laura')
        self.assertEqual(self.dueno_a.profile.nombre_negocio, 'La Espiga')

    def test_actualizar_el_perfil_no_cambia_los_horarios(self):
        HorarioAtencion.semana(self.empresa_a)
        HorarioAtencion.objects.filter(empresa=self.empresa_a, dia_semana=0).update(
            apertura=time(10, 0), cierre=time(12, 0))
        antes = _horas(self.empresa_a)
        self.client.force_login(self.dueno_a)
        self.client.post(reverse('perfil'), {
            'first_name': 'Laura', 'username': self.dueno_a.username, 'email': '',
            'nombre_empresa': 'Panadería Laura', 'nombre_negocio': '', 'negocio_tipo': 'otro',
            'descripcion_negocio': ''})
        self.assertEqual(_horas(self.empresa_a), antes)

    def test_el_empleado_sigue_actualizando_su_perfil(self):
        empleado = _crear_empleado(self.empresa_a)
        self.client.force_login(empleado)
        self.client.post(reverse('perfil'), {
            'first_name': 'Beatriz', 'last_name': 'Mora', 'username': empleado.username, 'email': ''})
        empleado.refresh_from_db()
        self.assertEqual(empleado.first_name, 'Beatriz')
