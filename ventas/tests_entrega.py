"""Sprint 1 / T1d (3.10.3): fecha y hora de entrega del pedido validada con el horario de atención (S15, S16)."""
from datetime import datetime, time
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from empresas.models import HorarioAtencion
from empresas.testing import crear_empresa_con_dueno
from ventas.models import ConfiguracionFactura, Venta
from ventas.tests import GastosVentaBase

QUITO = ZoneInfo('America/Guayaquil')
# "Ahora" fijo: lunes 23 de noviembre de 2026, 10:00 (hora de Guayaquil).
AHORA = datetime(2026, 11, 23, 10, 0, tzinfo=QUITO)
MENSAJE_PASADO = 'La fecha y hora de entrega ya pasó.'
MENSAJE_OBLIGATORIA = 'Elige la fecha y hora de entrega.'
MENSAJE_HORAS = 'Elige una hora entre 08:00 y 18:00.'


def local(dia, hora, minuto=0):
    """Datetime con zona de noviembre de 2026 (23 = lunes, 24 = martes, 25 = miércoles)."""
    return datetime(2026, 11, dia, hora, minuto, tzinfo=QUITO)


class EntregaBase(GastosVentaBase):
    """Empresa con IVA 15 %, horario inicial (lunes a domingo 08:00-18:00) y reloj fijo en AHORA."""

    def setUp(self):
        super().setUp()
        ConfiguracionFactura.objects.update_or_create(
            empresa=self.empresa, defaults={'porcentaje_iva': Decimal('15.00')},
        )
        parche = mock.patch('django.utils.timezone.now', return_value=AHORA)
        parche.start()
        self.addCleanup(parche.stop)

    def pedido(self, fecha_hora_entrega=None, empresa=None, **extra):
        datos = {'canal': 'tienda', 'tipo_entrega': 'retiro', 'metodo_pago': 'efectivo'}
        datos.update(extra)
        return Venta(
            empresa=empresa or self.empresa, cliente=self.cliente,
            fecha_hora_entrega=fecha_hora_entrega, **datos,
        )

    def validar(self, venta):
        venta.full_clean(exclude=['numero_factura'])

    def errores(self, venta):
        with self.assertRaises(ValidationError) as ctx:
            self.validar(venta)
        return ctx.exception.message_dict

    def cerrar(self, empresa, dia_semana):
        HorarioAtencion.semana(empresa)
        HorarioAtencion.objects.filter(empresa=empresa, dia_semana=dia_semana).update(
            abierto=False, apertura=None, cierre=None)


class FechaHoraEntregaTests(EntregaBase):
    """S15: el pedido se entrega el mismo día o se programa para otro día, dentro del horario."""

    def test_pedido_del_mismo_dia_dentro_del_horario_es_valido(self):
        self.validar(self.pedido(local(23, 15)))

    def test_pedido_de_un_dia_futuro_dentro_del_horario_es_valido(self):
        self.validar(self.pedido(local(24, 9, 30)))

    def test_el_pedido_guarda_fecha_y_hora_de_entrega(self):
        venta = self.pedido(local(24, 9, 30))
        venta.save()
        venta.refresh_from_db()
        self.assertEqual(venta.fecha_hora_entrega, local(24, 9, 30))
        self.assertFalse(hasattr(venta, 'hora_entrega'))

    def test_el_pedido_por_whatsapp_tambien_se_valida(self):
        errores = self.errores(self.pedido(local(23, 9), canal='whatsapp'))
        self.assertEqual(errores['fecha_hora_entrega'], [MENSAJE_PASADO])

    def test_fecha_y_hora_pasada_se_rechaza(self):
        for pasada in (local(23, 9, 59), local(22, 12)):
            errores = self.errores(self.pedido(pasada))
            self.assertEqual(errores['fecha_hora_entrega'], [MENSAJE_PASADO])

    def test_dia_cerrado_se_rechaza_con_el_mensaje_del_horario(self):
        self.cerrar(self.empresa, 2)  # miércoles
        errores = self.errores(self.pedido(local(25, 10)))
        self.assertEqual(errores['fecha_hora_entrega'], ['El negocio está cerrado los miércoles.'])

    def test_hora_fuera_de_apertura_y_cierre_se_rechaza(self):
        for fuera in (local(24, 7, 59), local(24, 19)):
            errores = self.errores(self.pedido(fuera))
            self.assertEqual(errores['fecha_hora_entrega'], [MENSAJE_HORAS])

    def test_la_hora_exacta_de_cierre_se_rechaza_y_la_de_apertura_se_acepta(self):
        errores = self.errores(self.pedido(local(24, 18)))
        self.assertEqual(errores['fecha_hora_entrega'], [MENSAJE_HORAS])
        self.validar(self.pedido(local(24, 8)))
        self.validar(self.pedido(local(24, 17, 59)))

    def test_pedido_sin_fecha_y_hora_de_entrega_se_rechaza(self):
        errores = self.errores(self.pedido(None))
        self.assertEqual(errores['fecha_hora_entrega'], [MENSAJE_OBLIGATORIA])

    def test_el_horario_personalizado_de_la_empresa_se_respeta(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=1).update(
            apertura=time(10, 0), cierre=time(12, 0))
        errores = self.errores(self.pedido(local(24, 9)))
        self.assertEqual(errores['fecha_hora_entrega'], ['Elige una hora entre 10:00 y 12:00.'])
        self.validar(self.pedido(local(24, 11)))

    def test_se_siguen_aplicando_las_reglas_de_domicilio(self):
        venta = self.pedido(local(24, 9), tipo_entrega='domicilio', direccion_entrega='', metodo_pago='efectivo')
        errores = self.errores(venta)
        self.assertIn('direccion_entrega', errores)
        self.assertIn('metodo_pago', errores)
        self.assertNotIn('fecha_hora_entrega', errores)

    def test_errores_de_fecha_y_de_domicilio_se_informan_juntos(self):
        venta = self.pedido(None, tipo_entrega='domicilio', direccion_entrega='', metodo_pago='transferencia')
        errores = self.errores(venta)
        self.assertEqual(errores['fecha_hora_entrega'], [MENSAJE_OBLIGATORIA])
        self.assertIn('direccion_entrega', errores)

    def test_un_pedido_rechazado_no_se_guarda_al_validar(self):
        self.errores(self.pedido(local(22, 12)))
        self.assertEqual(Venta.objects.count(), 0)


class EntregaMostradorTests(EntregaBase):
    """Preservación: la venta de mostrador no necesita ni valida fecha de entrega."""

    def test_venta_de_mostrador_sin_fecha_de_entrega_sigue_siendo_valida(self):
        venta = Venta(empresa=self.empresa, cliente=self.cliente)
        self.assertEqual(venta.canal, 'mostrador')
        self.validar(venta)

    def test_venta_de_mostrador_se_crea_igual_que_antes(self):
        venta = Venta.objects.create(empresa=self.empresa, cliente=self.cliente)
        venta.refresh_from_db()
        self.assertIsNone(venta.fecha_hora_entrega)
        self.assertEqual((venta.canal, venta.estado, venta.tipo_entrega), ('mostrador', 'completada', 'retiro'))
        self.assertTrue(venta.numero_factura.startswith('FAC-'))

    def test_el_mostrador_no_valida_el_horario_aunque_tenga_una_fecha(self):
        self.cerrar(self.empresa, 2)
        venta = Venta(empresa=self.empresa, cliente=self.cliente, fecha_hora_entrega=local(22, 3))
        self.validar(venta)

    def test_el_mostrador_sigue_aplicando_la_regla_de_domicilio(self):
        venta = Venta(empresa=self.empresa, cliente=self.cliente, tipo_entrega='domicilio', metodo_pago='transferencia')
        self.assertIn('direccion_entrega', self.errores(venta))


class EntregaAislamientoTests(EntregaBase):
    """S16: el horario de una empresa no afecta a otra."""

    def setUp(self):
        super().setUp()
        self.otra, _ = crear_empresa_con_dueno('otra-tienda')

    def test_el_dia_cerrado_de_una_empresa_no_afecta_a_la_otra(self):
        self.cerrar(self.empresa, 2)  # miércoles cerrado solo en la empresa principal
        errores = self.errores(self.pedido(local(25, 10)))
        self.assertEqual(errores['fecha_hora_entrega'], ['El negocio está cerrado los miércoles.'])
        self.validar(self.pedido(local(25, 10), empresa=self.otra))

    def test_las_horas_de_una_empresa_no_afectan_a_la_otra(self):
        HorarioAtencion.semana(self.otra)
        HorarioAtencion.objects.filter(empresa=self.otra, dia_semana=1).update(
            apertura=time(12, 0), cierre=time(14, 0))
        errores = self.errores(self.pedido(local(24, 9), empresa=self.otra))
        self.assertEqual(errores['fecha_hora_entrega'], ['Elige una hora entre 12:00 y 14:00.'])
        self.validar(self.pedido(local(24, 9)))


class MigracionEntregaTests(TransactionTestCase):
    """La migración 0015 reemplaza `hora_entrega` por `fecha_hora_entrega` y se puede revertir."""

    ANTERIOR = ('ventas', '0014_venta_token_unico')

    def _ejecutor(self):
        return MigrationExecutor(connection)

    def _hojas(self):
        return list(self._ejecutor().loader.graph.leaf_nodes())

    def _columnas(self):
        with connection.cursor() as cursor:
            return [c.name for c in connection.introspection.get_table_description(cursor, Venta._meta.db_table)]

    def test_la_migracion_reemplaza_la_hora_por_fecha_y_hora_y_se_revierte(self):
        hojas = self._hojas()
        try:
            self._ejecutor().migrate([self.ANTERIOR])
            columnas = self._columnas()
            self.assertIn('hora_entrega', columnas)
            self.assertNotIn('fecha_hora_entrega', columnas)

            self._ejecutor().migrate(hojas)
            columnas = self._columnas()
            self.assertNotIn('hora_entrega', columnas)
            self.assertIn('fecha_hora_entrega', columnas)
        finally:
            self._ejecutor().migrate(hojas)
        self.assertIn('fecha_hora_entrega', self._columnas())

    def test_las_ventas_existentes_sobreviven_con_la_entrega_vacia(self):
        hojas = self._hojas()
        try:
            self._ejecutor().migrate([self.ANTERIOR])
            apps_antes = self._ejecutor().loader.project_state([self.ANTERIOR]).apps
            Empresa = apps_antes.get_model('empresas', 'Empresa')
            Cliente = apps_antes.get_model('clientes', 'Cliente')
            VentaAntes = apps_antes.get_model('ventas', 'Venta')
            empresa = Empresa.objects.create(nombre='Vieja', slug='vieja-entrega')
            cliente = Cliente.objects.create(nombre='Cliente Viejo', ruc_cedula='0987654322')
            pk = VentaAntes.objects.create(
                empresa=empresa, cliente=cliente, numero_factura='FAC-000001', hora_entrega=time(9, 0)).pk

            self._ejecutor().migrate(hojas)

            venta = Venta.objects.get(pk=pk)
            self.assertIsNone(venta.fecha_hora_entrega)
            self.assertEqual((venta.canal, venta.estado), ('mostrador', 'completada'))
        finally:
            self._ejecutor().migrate(hojas)
