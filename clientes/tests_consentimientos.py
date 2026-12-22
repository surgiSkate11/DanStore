"""Tienda T4 (S4, LOPDP): consentimientos demostrables, específicos y revocables; historial que solo se agrega."""
from django.core.cache import caches
from django.test import TestCase

from empresas.testing import crear_empresa_con_dueno

from . import consentimientos
from .models import ConsentimientoCliente, CuentaCliente


class ConsentimientosBase(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, _ = crear_empresa_con_dueno('cafe-a')
        self.otra, _ = crear_empresa_con_dueno('cafe-b')
        self.cuenta = CuentaCliente.objects.create(empresa=self.empresa, nombre='Ana', email='ana@example.com',
                                                   password='x')


class HistorialDeConsentimientosTests(ConsentimientosBase):
    def test_otorgar_guarda_version_fecha_ip_y_empresa(self):
        fila = consentimientos.otorgar(self.cuenta, ConsentimientoCliente.TERMINOS, '203.0.113.7')
        self.assertEqual((fila.cuenta, fila.empresa, fila.finalidad, fila.version, fila.ip),
                         (self.cuenta, self.empresa, 'terminos_privacidad', consentimientos.VERSION_TEXTOS,
                          '203.0.113.7'))
        self.assertIsNotNone(fila.otorgado_en)
        self.assertIsNone(fila.revocado_en)
        self.assertTrue(consentimientos.vigente(self.cuenta, 'terminos_privacidad'))

    def test_sin_registro_no_hay_consentimiento(self):
        for finalidad in ('terminos_privacidad', 'promociones', 'sorteos_ranking'):
            self.assertFalse(consentimientos.vigente(self.cuenta, finalidad))

    def test_otorgar_dos_veces_no_duplica(self):
        consentimientos.otorgar(self.cuenta, 'promociones')
        consentimientos.otorgar(self.cuenta, 'promociones')
        self.assertEqual(ConsentimientoCliente.objects.filter(cuenta=self.cuenta).count(), 1)

    def test_revocar_marca_la_fecha_y_conserva_la_fila(self):
        consentimientos.otorgar(self.cuenta, 'promociones')
        self.assertTrue(consentimientos.revocar(self.cuenta, 'promociones'))
        self.assertFalse(consentimientos.vigente(self.cuenta, 'promociones'))
        fila = ConsentimientoCliente.objects.get(cuenta=self.cuenta)
        self.assertIsNotNone(fila.revocado_en)
        self.assertFalse(consentimientos.revocar(self.cuenta, 'promociones'))  # ya no había nada que revocar

    def test_otorgar_de_nuevo_tras_revocar_agrega_una_fila_nueva(self):
        consentimientos.otorgar(self.cuenta, 'promociones')
        consentimientos.revocar(self.cuenta, 'promociones')
        consentimientos.otorgar(self.cuenta, 'promociones')
        filas = ConsentimientoCliente.objects.filter(cuenta=self.cuenta).order_by('pk')
        self.assertEqual([f.revocado_en is None for f in filas], [False, True])
        self.assertTrue(consentimientos.vigente(self.cuenta, 'promociones'))

    def test_una_finalidad_no_activa_otra(self):
        consentimientos.otorgar(self.cuenta, 'terminos_privacidad')
        self.assertFalse(consentimientos.vigente(self.cuenta, 'promociones'))
        self.assertFalse(consentimientos.vigente(self.cuenta, 'sorteos_ranking'))

    def test_finalidad_desconocida_se_rechaza_sin_guardar_nada(self):
        with self.assertRaises(ValueError):
            consentimientos.otorgar(self.cuenta, 'vender_mis_datos')
        self.assertEqual(ConsentimientoCliente.objects.count(), 0)

    def test_el_historial_no_se_edita_ni_se_borra(self):
        fila = consentimientos.otorgar(self.cuenta, 'promociones')
        fila.version = 'otra'
        with self.assertRaises(ValueError):
            fila.save()
        with self.assertRaises(ValueError):
            fila.delete()
        fila.refresh_from_db()
        self.assertEqual(fila.version, consentimientos.VERSION_TEXTOS)

    def test_el_consentimiento_de_una_cuenta_no_vale_para_otra_tienda(self):
        otra_cuenta = CuentaCliente.objects.create(empresa=self.otra, nombre='Ana', email='ana@example.com',
                                                   password='x')
        consentimientos.otorgar(self.cuenta, 'promociones')
        self.assertFalse(consentimientos.vigente(otra_cuenta, 'promociones'))
