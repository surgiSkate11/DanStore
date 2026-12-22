"""Mega sistema T8 / F6 (S11): reglas de los modelos `Comprador` y `ConsentimientoComprador` y del servicio de consentimientos."""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from . import consentimientos
from .models import Comprador, ConsentimientoComprador

TERMINOS = 'terminos_plataforma'


def crear_comprador(email='ana@example.com', **extra):
    return Comprador.objects.create(email=email, nombre='Ana', password='hash', **extra)


class CompradorModeloTests(TestCase):
    def test_el_correo_se_guarda_en_minusculas_y_sin_espacios(self):
        comprador = crear_comprador('  Ana.Perez@EXAMPLE.com ')
        comprador.refresh_from_db()
        self.assertEqual(comprador.email, 'ana.perez@example.com')

    def test_el_correo_es_unico_sin_importar_las_mayusculas(self):
        crear_comprador('ana@example.com')
        with self.assertRaises(IntegrityError), transaction.atomic():
            crear_comprador('ANA@example.com')
        self.assertEqual(Comprador.objects.count(), 1)

    def test_la_base_rechaza_un_correo_con_mayusculas_aunque_se_salte_save(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Comprador.objects.bulk_create([Comprador(email='MAYUS@example.com', nombre='M', password='x')])

    def test_nace_inactivo_sin_verificar_y_sin_cedula(self):
        comprador = crear_comprador()
        self.assertFalse(comprador.activo)
        self.assertIsNone(comprador.verificado_en)
        self.assertIsNone(comprador.eliminado_en)
        self.assertIsNone(comprador.ultimo_ingreso)
        self.assertEqual(comprador.telefono, '')
        campos = {f.name for f in Comprador._meta.get_fields()}
        self.assertFalse({'cedula', 'ruc_cedula', 'ip'} & campos)
        self.assertTrue({'email', 'nombre', 'telefono', 'password', 'verificado_en', 'activo', 'creado_en',
                         'ultimo_ingreso', 'eliminado_en'} <= campos)

    def test_la_representacion_no_expone_el_correo(self):
        self.assertNotIn('ana@example.com', str(crear_comprador()))


class ConsentimientoModeloTests(TestCase):
    def setUp(self):
        self.comprador = crear_comprador()

    def crear(self, **extra):
        datos = {'comprador': self.comprador, 'finalidad': TERMINOS, 'version': '2026-12-22'}
        datos.update(extra)
        return ConsentimientoComprador.objects.create(**datos)

    def test_el_historial_solo_se_agrega(self):
        fila = self.crear()
        fila.version = 'otra'
        with self.assertRaises(ValueError):
            fila.save()
        with self.assertRaises(ValueError):
            fila.delete()
        with self.assertRaises(ValueError):
            ConsentimientoComprador.objects.all().delete()
        with self.assertRaises(ValueError):
            ConsentimientoComprador.objects.update(version='otra')
        with self.assertRaises(ValueError):
            ConsentimientoComprador.objects.bulk_update([fila], ['version'])
        fila.refresh_from_db()
        self.assertEqual(fila.version, '2026-12-22')

    def test_lo_unico_que_cambia_es_revocado_en(self):
        fila = self.crear()
        fila.revocado_en = timezone.now()
        fila.save(update_fields=['revocado_en'])
        fila.refresh_from_db()
        self.assertIsNotNone(fila.revocado_en)
        self.assertEqual(ConsentimientoComprador.objects.filter(pk=fila.pk).update(revocado_en=None), 1)

    def test_no_puede_haber_dos_consentimientos_vigentes_de_la_misma_finalidad(self):
        fila = self.crear()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.crear()
        fila.revocado_en = timezone.now()
        fila.save(update_fields=['revocado_en'])
        self.crear()  # revocado el anterior, se puede otorgar otra vez
        self.assertEqual(ConsentimientoComprador.objects.count(), 2)

    def test_un_comprador_con_historial_no_se_puede_borrar(self):
        self.crear()
        with self.assertRaises(ProtectedError):
            self.comprador.delete()
        self.assertEqual(ConsentimientoComprador.objects.count(), 1)

    def test_sin_ip_en_el_registro(self):
        self.assertNotIn('ip', {f.name for f in ConsentimientoComprador._meta.get_fields()})


class ServicioDeConsentimientosTests(TestCase):
    def setUp(self):
        self.comprador = crear_comprador()

    def test_otorgar_guarda_la_version_actual_y_es_idempotente(self):
        primero = consentimientos.otorgar(self.comprador, TERMINOS)
        segundo = consentimientos.otorgar(self.comprador, TERMINOS)
        self.assertEqual(primero.pk, segundo.pk)
        self.assertEqual(primero.version, consentimientos.VERSION_TEXTOS)
        self.assertTrue(consentimientos.vigente(self.comprador, TERMINOS))
        self.assertEqual(ConsentimientoComprador.objects.count(), 1)

    def test_una_finalidad_desconocida_se_rechaza_sin_escribir(self):
        with self.assertRaises(ValueError):
            consentimientos.otorgar(self.comprador, 'vender_mis_datos')
        self.assertEqual(ConsentimientoComprador.objects.count(), 0)

    def test_revocar_marca_la_fecha_conserva_la_fila_y_otorgar_agrega_otra(self):
        self.assertFalse(consentimientos.revocar(self.comprador, TERMINOS))
        consentimientos.otorgar(self.comprador, TERMINOS)
        self.assertTrue(consentimientos.revocar(self.comprador, TERMINOS))
        self.assertFalse(consentimientos.vigente(self.comprador, TERMINOS))
        self.assertEqual(ConsentimientoComprador.objects.filter(revocado_en__isnull=False).count(), 1)
        consentimientos.otorgar(self.comprador, TERMINOS)
        self.assertEqual(ConsentimientoComprador.objects.count(), 2)
        self.assertTrue(consentimientos.vigente(self.comprador, TERMINOS))

    def test_el_consentimiento_de_un_comprador_no_vale_para_otro(self):
        otro = crear_comprador('otro@example.com')
        consentimientos.otorgar(self.comprador, TERMINOS)
        self.assertFalse(consentimientos.vigente(otro, TERMINOS))
        self.assertFalse(consentimientos.revocar(otro, TERMINOS))
        self.assertTrue(consentimientos.vigente(self.comprador, TERMINOS))
