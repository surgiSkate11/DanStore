"""Íconos suaves visibles (odd/tasks/lote-2-diseno.md, T1, S1).

`bg-primary bg-opacity-10 text-primary` debe pintar un fondo tenue con el ícono en el color
de acento. styles.css forzaba `.bg-primary` a un color sólido con !important y el ícono
quedaba del mismo color que el fondo; además un degradado viejo ensuciaba los fondos suaves.
"""
import re

from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno

ICONO_SUAVE = 'bg-primary bg-opacity-10 text-primary'


def reglas_css():
    """Pares (selector, declaraciones) de static/css/styles.css, sin comentarios."""
    with open(finders.find('css/styles.css'), encoding='utf-8') as archivo:
        texto = re.sub(r'/\*.*?\*/', '', archivo.read(), flags=re.S)
    return [(sel.strip(), cuerpo) for sel, cuerpo in re.findall(r'([^{}]+)\{([^{}]*)\}', texto)]


class EstilosRespetanOpacidadTests(TestCase):
    def test_bg_primary_no_fuerza_un_fondo_solido_con_important(self):
        for selector, cuerpo in reglas_css():
            if re.search(r'\.bg-primary\b(?!:not\(\[class\*="bg-opacity"\]\))', selector):
                with self.subTest(selector=selector):
                    self.assertNotRegex(cuerpo, r'background(-color)?\s*:[^;]*!important')

    def test_ningun_fondo_de_color_lleva_el_degradado_viejo(self):
        for selector, cuerpo in reglas_css():
            if re.search(r'\.bg-(success|warning|info|primary)\b', selector):
                with self.subTest(selector=selector):
                    self.assertNotIn('background-image', cuerpo)

    def test_el_texto_del_acento_sigue_siendo_el_acento(self):
        cuerpos = [c for s, c in reglas_css() if s == '.text-primary']
        self.assertTrue(any('var(--ds-accent)' in c for c in cuerpos))


class PantallasConIconosSuavesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-iconos')
        cls.root = User.objects.create_superuser('root_iconos', 'root@example.com', 'Clave-prueba-123')
        cls.cliente = Cliente.objects.create(nombre='Ana', ruc_cedula='1712345678')
        cls.cliente.empresas.add(cls.empresa)

    def test_base_de_datos_y_configuracion_global_usan_el_icono_suave(self):
        self.client.force_login(self.root)
        for nombre in ('saas_control_panel', 'saas_configuracion'):
            with self.subTest(pantalla=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, ICONO_SUAVE)

    def test_pantallas_del_negocio_usan_el_icono_suave(self):
        self.client.force_login(self.dueno)
        for url in (reverse('lista_clientes'), reverse('detalle_cliente', args=[self.cliente.id]) + '?filtro=hoy'):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, ICONO_SUAVE)
