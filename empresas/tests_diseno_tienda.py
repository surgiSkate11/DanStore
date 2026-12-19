"""Tienda T7 (S10, S11): temas, tipografía, variantes y animaciones por tienda; dominio propio guardado sin activar."""
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from .models import AjustesTienda
from .testing import crear_empresa_con_dueno, plan_con_modulos


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('diseno-a')
        self.otra, _ = crear_empresa_con_dueno('diseno-b')
        self.client.force_login(self.dueno)
        self.url = reverse('diseno_tienda')

    def datos(self, **extra):
        datos = {'tema': 'moderno', 'tipografia': 'redondeada', 'tarjetas': 'compacta', 'portada': 'banner',
                 'animaciones': 'on', 'dominio_personalizado': ''}
        datos.update(extra)
        return datos


class ModeloTests(Base):
    def test_valores_por_defecto(self):
        a = AjustesTienda.de(self.empresa)
        self.assertEqual((a.tema, a.tipografia, a.tarjetas, a.portada, a.animaciones, a.dominio_personalizado),
                         ('clasico', 'elegante', 'grande', 'simple', True, None))

    def test_dominio_invalido_no_pasa_la_validacion(self):
        a = AjustesTienda.de(self.empresa)
        for malo in ('http://tienda.com', 'tienda com', 'sin-punto', '-malo.com', 'a' * 64 + '.com'):
            with self.subTest(dominio=malo):
                a.dominio_personalizado = malo
                with self.assertRaises(ValidationError):
                    a.full_clean()


class PantallaDisenoTests(Base):
    def test_guardar_el_diseno(self):
        respuesta = self.client.post(self.url, self.datos(dominio_personalizado='Tienda.Ejemplo.com'), follow=True)
        a = AjustesTienda.de(self.empresa)
        self.assertEqual((a.tema, a.tipografia, a.tarjetas, a.portada, a.animaciones),
                         ('moderno', 'redondeada', 'compacta', 'banner', True))
        self.assertEqual(a.dominio_personalizado, 'tienda.ejemplo.com')
        self.assertContains(respuesta, 'Diseño de la tienda guardado.')
        self.assertContains(respuesta, 'El dominio propio todavía no está activo')

    def test_sin_animaciones(self):
        self.client.post(self.url, {k: v for k, v in self.datos().items() if k != 'animaciones'})
        self.assertFalse(AjustesTienda.de(self.empresa).animaciones)

    def test_una_opcion_que_no_existe_no_guarda_nada(self):
        respuesta = self.client.post(self.url, self.datos(tema='inventado'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(AjustesTienda.de(self.empresa).tema, 'clasico')

    def test_el_mismo_dominio_no_puede_ser_de_dos_tiendas(self):
        AjustesTienda.objects.update_or_create(empresa=self.otra, defaults={'dominio_personalizado': 'compartido.com'})
        respuesta = self.client.post(self.url, self.datos(dominio_personalizado='compartido.com'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Ese dominio ya lo usa otra tienda.')
        self.assertIsNone(AjustesTienda.de(self.empresa).dominio_personalizado)

    def test_sin_el_modulo_tienda_no_se_entra(self):
        _, dueno = crear_empresa_con_dueno('diseno-sin', plan=plan_con_modulos('ventas'))
        self.client.force_login(dueno)
        self.assertEqual(self.client.get(self.url).status_code, 302)


class TiendaPublicaAplicaElDisenoTests(Base):
    def test_la_tienda_usa_las_clases_del_tema_y_respeta_reducir_movimiento(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={
            'tema': 'minimal', 'tipografia': 'moderna', 'tarjetas': 'lista', 'portada': 'simple'})
        html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        self.assertIn('class="tema-minimal letra-moderna tarjetas-lista portada-simple"', html)
        self.assertIn('prefers-reduced-motion: reduce', html)

    def test_sin_animaciones_la_tienda_lo_marca(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'animaciones': False})
        html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        self.assertIn('sin-animaciones', html)

    def test_el_dominio_propio_no_cambia_la_direccion_de_la_tienda(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'dominio_personalizado': 'mia.com'})
        self.assertEqual(self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).status_code, 200)


class MenuDelModuloTests(Base):
    def test_el_grupo_tienda_enlaza_a_todas_sus_pantallas_y_sin_modulo_ninguna(self):
        html = self.client.get(reverse('diseno_tienda')).content.decode()
        for nombre in ('diseno_tienda', 'entrega_tienda', 'horarios_tienda', 'cuentas_bancarias'):
            self.assertIn(f'href="{reverse(nombre)}"', html)
        _, dueno = crear_empresa_con_dueno('menu-sin', plan=plan_con_modulos('ventas'))
        self.client.force_login(dueno)
        html = self.client.get(reverse('dashboard_tenant')).content.decode()
        for nombre in ('diseno_tienda', 'entrega_tienda', 'horarios_tienda', 'cuentas_bancarias'):
            self.assertNotIn(f'href="{reverse(nombre)}"', html)
