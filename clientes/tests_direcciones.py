"""P2 T1 (S2, S7): direcciones guardadas del cliente de la tienda, gestionadas desde «Mi cuenta»."""
from decimal import Decimal

from django.contrib import admin
from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse

from empresas.models import SuscripcionEmpresa, ZonaEnvio
from empresas.testing import crear_empresa_con_dueno

from .cuentas import crear_cuenta
from .models import CuentaCliente, DireccionEntrega

CLAVE = 'Clave-segura-123'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.addCleanup(caches['ratelimit'].clear)
        self.tienda, _ = crear_empresa_con_dueno('tienda-a')
        self.otra_tienda, _ = crear_empresa_con_dueno('tienda-b')
        self.zona = ZonaEnvio.objects.create(empresa=self.tienda, nombre='Centro', costo=Decimal('1.50'))
        self.zona_ajena = ZonaEnvio.objects.create(empresa=self.otra_tienda, nombre='Norte', costo=Decimal('2'))
        self.ana = crear_cuenta(self.tienda, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        self.beto = crear_cuenta(self.tienda, 'Beto Ruiz', '0997654321', 'beto@example.com', CLAVE, cedula='1102030405')
        self.cuenta_b = crear_cuenta(self.otra_tienda, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE,
                                     cedula='0102030405')

    def url(self, nombre, *args, empresa=None):
        return reverse(nombre, args=[(empresa or self.tienda).slug, *args])

    def ingresar(self, correo='ana@example.com', empresa=None):
        respuesta = self.client.post(self.url('tienda_ingresar', empresa=empresa),
                                     {'usuario': correo, 'password': CLAVE})
        self.assertEqual(respuesta.status_code, 302)

    def direccion(self, cuenta, alias='Casa', predeterminada=False, zona=None, direccion='Av. Principal 123'):
        return DireccionEntrega.objects.create(cuenta=cuenta, alias=alias, direccion=direccion, zona=zona,
                                               referencia='Portón verde', predeterminada=predeterminada)

    def datos(self, **extra):
        datos = {'alias': 'Casa', 'direccion': 'Av. Principal 123 y Calle 2', 'zona': str(self.zona.pk),
                 'referencia': 'Portón verde'}
        datos.update(extra)
        return datos


class ModeloTests(Base):
    def test_la_direccion_cuelga_de_la_cuenta_y_su_empresa_sale_de_ella(self):
        direccion = self.direccion(self.ana)
        self.assertEqual(direccion.cuenta, self.ana)
        self.assertEqual(direccion.empresa, self.tienda)
        self.assertIn(direccion, self.ana.direcciones.all())

    def test_el_admin_la_registra(self):
        self.assertIn(DireccionEntrega, admin.site._registry)


class SesionTests(Base):
    def test_sin_sesion_mi_cuenta_manda_a_ingresar(self):
        respuesta = self.client.get(self.url('tienda_mis_direcciones'))
        self.assertRedirects(respuesta, self.url('tienda_ingresar'), fetch_redirect_response=False)

    def test_sin_sesion_no_se_puede_crear_editar_borrar_ni_marcar(self):
        direccion = self.direccion(self.ana, predeterminada=True)
        otra = self.direccion(self.ana, alias='Trabajo')
        for nombre, args, datos in (
            ('tienda_direccion_nueva', (), self.datos()),
            ('tienda_direccion_editar', (direccion.pk,), self.datos(alias='Hackeada')),
            ('tienda_direccion_eliminar', (direccion.pk,), {}),
            ('tienda_direccion_predeterminada', (otra.pk,), {}),
        ):
            with self.subTest(vista=nombre):
                respuesta = self.client.post(self.url(nombre, *args), datos)
                self.assertRedirects(respuesta, self.url('tienda_ingresar'), fetch_redirect_response=False)
        self.assertEqual(DireccionEntrega.objects.count(), 2)
        direccion.refresh_from_db()
        otra.refresh_from_db()
        self.assertEqual(direccion.alias, 'Casa')
        self.assertTrue(direccion.predeterminada)
        self.assertFalse(otra.predeterminada)

    def test_tienda_cerrada_da_404(self):
        self.ingresar()
        SuscripcionEmpresa.objects.filter(empresa=self.tienda).delete()
        self.assertEqual(self.client.get(self.url('tienda_mis_direcciones')).status_code, 404)


class ListaTests(Base):
    def test_mi_cuenta_muestra_solo_mis_direcciones(self):
        self.direccion(self.ana, alias='Mi casa')
        self.direccion(self.beto, alias='Casa de Beto')
        self.direccion(self.cuenta_b, alias='Casa en la otra tienda')
        self.ingresar()
        respuesta = self.client.get(self.url('tienda_mis_direcciones'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Mi casa')
        self.assertNotContains(respuesta, 'Casa de Beto')
        self.assertNotContains(respuesta, 'Casa en la otra tienda')

    def test_sin_direcciones_lo_dice(self):
        self.ingresar()
        self.assertContains(self.client.get(self.url('tienda_mis_direcciones')), 'Aún no tienes direcciones guardadas.')


class CrearTests(Base):
    def setUp(self):
        super().setUp()
        self.ingresar()

    def test_agregar_guarda_en_mi_cuenta_y_la_primera_queda_predeterminada(self):
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos())
        self.assertRedirects(respuesta, self.url('tienda_mis_direcciones'), fetch_redirect_response=False)
        direccion = DireccionEntrega.objects.get()
        self.assertEqual(direccion.cuenta, self.ana)
        self.assertEqual((direccion.alias, direccion.zona, direccion.referencia),
                         ('Casa', self.zona, 'Portón verde'))
        self.assertTrue(direccion.predeterminada)

    def test_la_segunda_no_le_quita_la_predeterminada_a_la_primera(self):
        self.client.post(self.url('tienda_direccion_nueva'), self.datos())
        self.client.post(self.url('tienda_direccion_nueva'), self.datos(alias='Trabajo'))
        self.assertEqual(list(DireccionEntrega.objects.order_by('pk').values_list('alias', 'predeterminada')),
                         [('Casa', True), ('Trabajo', False)])

    def test_agregar_marcando_predeterminada_deja_una_sola(self):
        self.client.post(self.url('tienda_direccion_nueva'), self.datos())
        self.client.post(self.url('tienda_direccion_nueva'), self.datos(alias='Trabajo', predeterminada='on'))
        self.assertEqual(list(DireccionEntrega.objects.filter(predeterminada=True).values_list('alias', flat=True)),
                         ['Trabajo'])

    def test_sin_direccion_se_rechaza_con_su_mensaje_y_no_guarda(self):
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos(direccion='  '))
        self.assertContains(respuesta, 'Escribe la dirección de entrega.', status_code=400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_sin_zona_se_rechaza_si_la_tienda_tiene_zonas(self):
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos(zona=''))
        self.assertContains(respuesta, 'Elige tu zona de entrega.', status_code=400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_la_zona_de_otra_tienda_no_vale(self):
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos(zona=str(self.zona_ajena.pk)))
        self.assertContains(respuesta, 'Elige tu zona de entrega.', status_code=400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_una_zona_inactiva_no_vale(self):
        ZonaEnvio.objects.filter(pk=self.zona.pk).update(activa=False)
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos())
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_sin_zonas_en_la_tienda_la_zona_es_opcional(self):
        ZonaEnvio.objects.filter(empresa=self.tienda).delete()
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos(zona=''))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIsNone(DireccionEntrega.objects.get().zona)

    def test_hay_un_maximo_de_direcciones_por_cuenta(self):
        for numero in range(DireccionEntrega.MAXIMO_POR_CUENTA):
            self.direccion(self.ana, alias=f'Casa {numero}')
        respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos(alias='Una más'))
        self.assertContains(respuesta, 'Ya guardaste el máximo de 10 direcciones. Borra una para agregar otra.',
                            status_code=400)
        self.assertEqual(DireccionEntrega.objects.count(), DireccionEntrega.MAXIMO_POR_CUENTA)

    def test_crear_por_get_no_existe(self):
        self.assertEqual(self.client.get(self.url('tienda_direccion_nueva')).status_code, 405)


class EditarTests(Base):
    def setUp(self):
        super().setUp()
        self.mia = self.direccion(self.ana, predeterminada=True)
        self.de_beto = self.direccion(self.beto, alias='Casa de Beto', predeterminada=True)
        self.de_otra_tienda = self.direccion(self.cuenta_b, alias='Casa B', predeterminada=True)
        self.ingresar()

    def test_ver_el_formulario_de_edicion_con_sus_datos(self):
        respuesta = self.client.get(self.url('tienda_direccion_editar', self.mia.pk))
        self.assertContains(respuesta, 'Av. Principal 123')

    def test_editar_la_propia(self):
        respuesta = self.client.post(self.url('tienda_direccion_editar', self.mia.pk),
                                     self.datos(alias='Oficina', direccion='Calle Nueva 5', referencia='Piso 2'))
        self.assertRedirects(respuesta, self.url('tienda_mis_direcciones'), fetch_redirect_response=False)
        self.mia.refresh_from_db()
        self.assertEqual((self.mia.alias, self.mia.direccion, self.mia.referencia),
                         ('Oficina', 'Calle Nueva 5', 'Piso 2'))
        self.assertTrue(self.mia.predeterminada)

    def test_editar_con_datos_invalidos_no_cambia_nada(self):
        respuesta = self.client.post(self.url('tienda_direccion_editar', self.mia.pk), self.datos(direccion=''))
        self.assertContains(respuesta, 'Escribe la dirección de entrega.', status_code=400)
        self.mia.refresh_from_db()
        self.assertEqual(self.mia.direccion, 'Av. Principal 123')

    def test_la_de_otro_cliente_da_404_y_no_cambia(self):
        respuesta = self.client.post(self.url('tienda_direccion_editar', self.de_beto.pk), self.datos(alias='Robada'))
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(self.client.get(self.url('tienda_direccion_editar', self.de_beto.pk)).status_code, 404)
        self.de_beto.refresh_from_db()
        self.assertEqual(self.de_beto.alias, 'Casa de Beto')

    def test_la_de_otra_tienda_da_404_y_no_cambia(self):
        respuesta = self.client.post(self.url('tienda_direccion_editar', self.de_otra_tienda.pk),
                                     self.datos(alias='Robada'))
        self.assertEqual(respuesta.status_code, 404)
        self.de_otra_tienda.refresh_from_db()
        self.assertEqual(self.de_otra_tienda.alias, 'Casa B')

    def test_con_sesion_en_otra_tienda_mi_direccion_da_404_desde_esa_tienda(self):
        self.ingresar(empresa=self.otra_tienda)
        respuesta = self.client.post(self.url('tienda_direccion_editar', self.mia.pk, empresa=self.otra_tienda),
                                     self.datos(alias='Cruzada'))
        self.assertEqual(respuesta.status_code, 404)
        self.mia.refresh_from_db()
        self.assertEqual(self.mia.alias, 'Casa')


class BorrarTests(Base):
    def setUp(self):
        super().setUp()
        self.casa = self.direccion(self.ana, alias='Casa', predeterminada=True)
        self.trabajo = self.direccion(self.ana, alias='Trabajo')
        self.de_beto = self.direccion(self.beto, alias='Casa de Beto', predeterminada=True)
        self.ingresar()

    def test_borrar_la_propia(self):
        respuesta = self.client.post(self.url('tienda_direccion_eliminar', self.trabajo.pk))
        self.assertRedirects(respuesta, self.url('tienda_mis_direcciones'), fetch_redirect_response=False)
        self.assertFalse(DireccionEntrega.objects.filter(pk=self.trabajo.pk).exists())

    def test_borrar_la_predeterminada_pasa_la_marca_a_otra_de_la_cuenta(self):
        self.client.post(self.url('tienda_direccion_eliminar', self.casa.pk))
        self.trabajo.refresh_from_db()
        self.assertTrue(self.trabajo.predeterminada)

    def test_borrar_la_ultima_deja_la_cuenta_sin_direcciones(self):
        self.client.post(self.url('tienda_direccion_eliminar', self.trabajo.pk))
        self.client.post(self.url('tienda_direccion_eliminar', self.casa.pk))
        self.assertFalse(self.ana.direcciones.exists())

    def test_la_de_otro_cliente_da_404_y_sigue_existiendo(self):
        respuesta = self.client.post(self.url('tienda_direccion_eliminar', self.de_beto.pk))
        self.assertEqual(respuesta.status_code, 404)
        self.assertTrue(DireccionEntrega.objects.filter(pk=self.de_beto.pk).exists())

    def test_borrar_por_get_no_existe_y_no_borra(self):
        respuesta = self.client.get(self.url('tienda_direccion_eliminar', self.trabajo.pk))
        self.assertEqual(respuesta.status_code, 405)
        self.assertTrue(DireccionEntrega.objects.filter(pk=self.trabajo.pk).exists())


class PredeterminadaTests(Base):
    def setUp(self):
        super().setUp()
        self.casa = self.direccion(self.ana, alias='Casa', predeterminada=True)
        self.trabajo = self.direccion(self.ana, alias='Trabajo')
        self.de_beto = self.direccion(self.beto, alias='Casa de Beto')
        self.ingresar()

    def test_marcar_otra_cambia_la_predeterminada(self):
        respuesta = self.client.post(self.url('tienda_direccion_predeterminada', self.trabajo.pk))
        self.assertRedirects(respuesta, self.url('tienda_mis_direcciones'), fetch_redirect_response=False)
        self.assertEqual(list(self.ana.direcciones.filter(predeterminada=True)), [self.trabajo])

    def test_no_toca_las_de_otros_clientes(self):
        DireccionEntrega.objects.filter(pk=self.de_beto.pk).update(predeterminada=True)
        self.client.post(self.url('tienda_direccion_predeterminada', self.trabajo.pk))
        self.de_beto.refresh_from_db()
        self.assertTrue(self.de_beto.predeterminada)

    def test_la_de_otro_cliente_da_404_y_no_cambia_nada(self):
        respuesta = self.client.post(self.url('tienda_direccion_predeterminada', self.de_beto.pk))
        self.assertEqual(respuesta.status_code, 404)
        self.de_beto.refresh_from_db()
        self.casa.refresh_from_db()
        self.assertFalse(self.de_beto.predeterminada)
        self.assertTrue(self.casa.predeterminada)


class CuentaIntactaTests(Base):
    def test_ingresar_y_salir_siguen_igual(self):
        self.ingresar()
        self.assertEqual(self.client.post(self.url('tienda_salir')).status_code, 302)
        self.assertEqual(self.client.get(self.url('tienda_mis_direcciones')).status_code, 302)
        self.assertEqual(CuentaCliente.objects.count(), 3)


class UbicacionTests(Base):
    """P2 T5 (S8): latitud y longitud opcionales de la dirección guardada, validadas en el servidor."""
    MSG_LATITUD = 'La latitud debe estar entre -90 y 90.'
    MSG_LONGITUD = 'La longitud debe estar entre -180 y 180.'
    MSG_INVALIDA = 'Escribe un número válido para la ubicación.'
    MSG_JUNTAS = 'Indica la latitud y la longitud juntas, o deja las dos vacías.'

    def setUp(self):
        super().setUp()
        self.ingresar()

    def test_guarda_latitud_y_longitud_validas(self):
        respuesta = self.client.post(self.url('tienda_direccion_nueva'),
                                     self.datos(latitud='-2.170998', longitud='-79.922359'))
        self.assertRedirects(respuesta, self.url('tienda_mis_direcciones'), fetch_redirect_response=False)
        direccion = DireccionEntrega.objects.get()
        self.assertEqual((direccion.latitud, direccion.longitud), (Decimal('-2.170998'), Decimal('-79.922359')))

    def test_sin_ubicacion_se_guarda_igual_y_queda_vacia(self):
        self.client.post(self.url('tienda_direccion_nueva'), self.datos())
        direccion = DireccionEntrega.objects.get()
        self.assertEqual((direccion.latitud, direccion.longitud), (None, None))

    def test_los_limites_exactos_valen(self):
        self.client.post(self.url('tienda_direccion_nueva'), self.datos(latitud='90', longitud='-180'))
        direccion = DireccionEntrega.objects.get()
        self.assertEqual((direccion.latitud, direccion.longitud), (Decimal('90'), Decimal('-180')))

    def test_el_gps_con_muchos_decimales_se_redondea_a_seis(self):
        self.client.post(self.url('tienda_direccion_nueva'),
                         self.datos(latitud='-2.1709981234567', longitud='-79.9223594999999'))
        direccion = DireccionEntrega.objects.get()
        self.assertEqual((direccion.latitud, direccion.longitud), (Decimal('-2.170998'), Decimal('-79.922359')))

    def test_latitud_fuera_de_rango_se_rechaza_y_no_guarda(self):
        for valor in ('90.000001', '-91', '1000'):
            with self.subTest(latitud=valor):
                respuesta = self.client.post(self.url('tienda_direccion_nueva'),
                                             self.datos(latitud=valor, longitud='-79.9'))
                self.assertContains(respuesta, self.MSG_LATITUD, status_code=400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_longitud_fuera_de_rango_se_rechaza_y_no_guarda(self):
        for valor in ('180.000001', '-181', '9999'):
            with self.subTest(longitud=valor):
                respuesta = self.client.post(self.url('tienda_direccion_nueva'),
                                             self.datos(latitud='-2.1', longitud=valor))
                self.assertContains(respuesta, self.MSG_LONGITUD, status_code=400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_texto_o_valores_especiales_se_rechazan(self):
        for valor in ('abc', 'NaN', 'Infinity'):
            with self.subTest(valor=valor):
                respuesta = self.client.post(self.url('tienda_direccion_nueva'),
                                             self.datos(latitud=valor, longitud='-79.9'))
                self.assertContains(respuesta, self.MSG_INVALIDA, status_code=400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_una_sola_de_las_dos_se_rechaza(self):
        for extra in ({'latitud': '-2.1'}, {'longitud': '-79.9'}):
            with self.subTest(extra=extra):
                respuesta = self.client.post(self.url('tienda_direccion_nueva'), self.datos(**extra))
                self.assertContains(respuesta, self.MSG_JUNTAS, status_code=400)
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_editar_cambia_la_ubicacion_y_se_puede_quitar(self):
        direccion = self.direccion(self.ana, predeterminada=True)
        self.client.post(self.url('tienda_direccion_editar', direccion.pk),
                         self.datos(latitud='-0.180653', longitud='-78.467834'))
        direccion.refresh_from_db()
        self.assertEqual((direccion.latitud, direccion.longitud), (Decimal('-0.180653'), Decimal('-78.467834')))
        self.client.post(self.url('tienda_direccion_editar', direccion.pk), self.datos())
        direccion.refresh_from_db()
        self.assertEqual((direccion.latitud, direccion.longitud), (None, None))

    def test_editar_con_ubicacion_invalida_no_cambia_nada(self):
        direccion = self.direccion(self.ana, predeterminada=True)
        DireccionEntrega.objects.filter(pk=direccion.pk).update(latitud=Decimal('-2.1'), longitud=Decimal('-79.9'))
        respuesta = self.client.post(self.url('tienda_direccion_editar', direccion.pk),
                                     self.datos(alias='Otra', latitud='95', longitud='-79.9'))
        self.assertContains(respuesta, self.MSG_LATITUD, status_code=400)
        direccion.refresh_from_db()
        self.assertEqual((direccion.alias, direccion.latitud, direccion.longitud),
                         ('Casa', Decimal('-2.1'), Decimal('-79.9')))

    def test_el_formulario_de_editar_muestra_la_ubicacion_guardada(self):
        direccion = self.direccion(self.ana, predeterminada=True)
        DireccionEntrega.objects.filter(pk=direccion.pk).update(latitud=Decimal('-2.170998'),
                                                                longitud=Decimal('-79.922359'))
        respuesta = self.client.get(self.url('tienda_direccion_editar', direccion.pk))
        self.assertContains(respuesta, 'value="-2.170998"')
        self.assertContains(respuesta, 'value="-79.922359"')


class IntegracionConMiCuentaTests(Base):
    """Las direcciones cuelgan de la «Mi cuenta» de la integración (`tienda_mi_cuenta`), no la duplican."""

    def test_las_rutas_de_direcciones_viven_bajo_mi_cuenta(self):
        self.assertEqual(self.url('tienda_mi_cuenta'), '/tienda/tienda-a/mi-cuenta/')
        self.assertEqual(self.url('tienda_mis_direcciones'), '/tienda/tienda-a/mi-cuenta/direcciones/')
        self.assertEqual(self.url('tienda_direccion_nueva'), '/tienda/tienda-a/mi-cuenta/direcciones/nueva/')
        self.assertEqual(self.url('tienda_direccion_editar', 7), '/tienda/tienda-a/mi-cuenta/direcciones/7/editar/')

    def test_mi_cuenta_enlaza_a_mis_direcciones(self):
        self.ingresar()
        respuesta = self.client.get(self.url('tienda_mi_cuenta'))
        self.assertContains(respuesta, f'href="{self.url("tienda_mis_direcciones")}"')
        self.assertContains(respuesta, 'Mis direcciones')

    def test_mi_cuenta_sigue_mostrando_correo_y_datos(self):
        self.ingresar()
        respuesta = self.client.get(self.url('tienda_mi_cuenta'))
        self.assertContains(respuesta, 'Guardar mis datos')
        self.assertContains(respuesta, 'ana@example.com')

    def test_mis_direcciones_ya_no_responde_en_la_ruta_vieja(self):
        self.ingresar()
        self.assertEqual(self.client.get('/tienda/tienda-a/cuenta/').status_code, 404)
