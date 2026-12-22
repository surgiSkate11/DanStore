"""Tienda T3 (S6): entrega (retiro/domicilio) y zonas con tarifa fija, configuradas solo en el módulo Tienda."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import AjustesTienda, ZonaEnvio
from .testing import crear_empresa_con_dueno, plan_con_modulos


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('entrega-a')
        self.otra, _ = crear_empresa_con_dueno('entrega-b')
        self.client.force_login(self.dueno)
        self.url = reverse('entrega_tienda')

    def mensajes(self, respuesta):
        return [str(m) for m in respuesta.context['messages']] if respuesta.context else []


class AjustesPorDefectoTests(Base):
    def test_una_tienda_nueva_ofrece_retiro_y_domicilio_y_deja_comprar_como_invitado(self):
        ajustes = AjustesTienda.de(self.empresa)
        self.assertEqual((ajustes.retiro_activo, ajustes.domicilio_activo, ajustes.exige_cuenta), (True, True, False))

    def test_las_zonas_activas_son_solo_las_de_esa_empresa_y_en_orden(self):
        ZonaEnvio.objects.create(empresa=self.empresa, nombre='Norte', costo=Decimal('2.50'), orden=2)
        ZonaEnvio.objects.create(empresa=self.empresa, nombre='Centro', costo=Decimal('1.00'), orden=1)
        ZonaEnvio.objects.create(empresa=self.empresa, nombre='Lejos', costo=Decimal('9'), activa=False)
        ZonaEnvio.objects.create(empresa=self.otra, nombre='Ajena', costo=Decimal('3'))
        self.assertEqual([z.nombre for z in ZonaEnvio.activas_de(self.empresa)], ['Centro', 'Norte'])


class PantallaEntregaTests(Base):
    def test_la_pantalla_muestra_las_opciones_y_las_zonas(self):
        ZonaEnvio.objects.create(empresa=self.empresa, nombre='Centro', costo=Decimal('1.50'))
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        for texto in ('Retiro en el local', 'Envío a domicilio', 'Centro', '1.50'):
            self.assertContains(respuesta, texto)

    def test_guardar_las_opciones_de_entrega(self):
        respuesta = self.client.post(self.url, {'accion': 'ajustes', 'retiro_activo': 'on'}, follow=True)
        ajustes = AjustesTienda.de(self.empresa)
        self.assertEqual((ajustes.retiro_activo, ajustes.domicilio_activo, ajustes.exige_cuenta), (True, False, False))
        self.assertIn('Opciones de entrega guardadas.', self.mensajes(respuesta))

    def test_no_se_pueden_apagar_retiro_y_domicilio_a_la_vez(self):
        respuesta = self.client.post(self.url, {'accion': 'ajustes'}, follow=True)
        self.assertIn('Deja activo al menos el retiro en el local o el envío a domicilio.', self.mensajes(respuesta))
        ajustes = AjustesTienda.de(self.empresa)
        self.assertEqual((ajustes.retiro_activo, ajustes.domicilio_activo), (True, True))

    def test_agregar_una_zona_con_su_tarifa(self):
        respuesta = self.client.post(self.url, {'accion': 'zona', 'nombre': ' Norte ', 'costo': '2.75'}, follow=True)
        zona = ZonaEnvio.objects.get()
        self.assertEqual((zona.empresa, zona.nombre, zona.costo), (self.empresa, 'Norte', Decimal('2.75')))
        self.assertIn('Zona «Norte» agregada.', self.mensajes(respuesta))

    def test_tarifa_negativa_o_sin_nombre_o_repetida_se_rechaza(self):
        ZonaEnvio.objects.create(empresa=self.empresa, nombre='Norte', costo=Decimal('1'))
        for datos, mensaje in (({'nombre': 'Sur', 'costo': '-1'}, 'La tarifa no puede ser negativa.'),
                               ({'nombre': '', 'costo': '1'}, 'Escribe el nombre de la zona.'),
                               ({'nombre': 'norte', 'costo': '1'}, 'Ya tienes una zona con ese nombre.')):
            with self.subTest(datos=datos):
                respuesta = self.client.post(self.url, dict(datos, accion='zona'), follow=True)
                self.assertIn(mensaje, self.mensajes(respuesta))
        self.assertEqual(ZonaEnvio.objects.count(), 1)

    def test_activar_y_quitar_una_zona_solo_de_la_propia_empresa(self):
        propia = ZonaEnvio.objects.create(empresa=self.empresa, nombre='Centro', costo=Decimal('1'))
        ajena = ZonaEnvio.objects.create(empresa=self.otra, nombre='Ajena', costo=Decimal('1'))
        self.client.post(self.url, {'accion': 'alternar_zona', 'zona': propia.pk})
        propia.refresh_from_db()
        self.assertFalse(propia.activa)
        self.client.post(self.url, {'accion': 'alternar_zona', 'zona': ajena.pk})
        self.client.post(self.url, {'accion': 'quitar_zona', 'zona': ajena.pk})
        ajena.refresh_from_db()
        self.assertTrue(ajena.activa)
        self.client.post(self.url, {'accion': 'quitar_zona', 'zona': propia.pk})
        self.assertFalse(ZonaEnvio.objects.filter(pk=propia.pk).exists())

    def test_sin_el_modulo_tienda_no_se_entra(self):
        _, dueno = crear_empresa_con_dueno('entrega-sin', plan=plan_con_modulos('ventas'))
        self.client.force_login(dueno)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, {'accion': 'zona', 'nombre': 'X', 'costo': '1'})
        self.assertFalse(ZonaEnvio.objects.exists())
