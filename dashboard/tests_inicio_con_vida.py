"""Inicio con más vida (odd/tasks/inicio-con-vida.md, T1, S1-S2).

El pulido visual no cambia el contenido: las secciones de datos siguen, un plan sin ventas
sigue sin cifras de ventas, y el movimiento solo se pide si la persona no lo redujo.
"""
from decimal import Decimal

from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from productos.models import Producto
from ventas.models import Venta


class InicioConVidaTests(TestCase):
    def inicio(self, usuario):
        self.client.force_login(usuario)
        respuesta = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_dueno_con_plan_completo_conserva_todas_las_secciones(self):
        empresa, dueno = crear_empresa_con_dueno('tienda-vida')
        Producto.objects.create(empresa=empresa, nombre='Café', precio=Decimal('2.00'), stock=1, estado='disponible')
        cliente = Cliente.objects.create(nombre='Ana', ruc_cedula='1712345678')
        cliente.empresas.add(empresa)
        Venta.objects.create(empresa=empresa, cliente=cliente, total=Decimal('45.50'))
        respuesta = self.inicio(dueno)
        for texto in ('Vendido hoy', 'Vendido este mes', 'Ticket promedio', 'Por cobrar',
                      'Utilidad estimada del mes', 'Este mes vs. el anterior', 'Ventas por estado',
                      'Stock por agotarse', 'Café', 'Nueva venta', 'Así va <strong>Tienda-Vida</strong> hoy',
                      'id="acumuladoChart"', 'id="estadosChart"', 'id="acumulado-data"', 'id="estados-data"'):
            with self.subTest(texto=texto):
                self.assertContains(respuesta, texto)

    def test_saluda_con_la_fecha_y_no_cambia_el_titulo(self):
        _, dueno = crear_empresa_con_dueno('tienda-saludo')
        respuesta = self.inicio(dueno)
        self.assertContains(respuesta, 'inicio-eyebrow')
        self.assertRegex(respuesta.content.decode(), r'Buenos días|Buenas tardes|Buenas noches')
        self.assertContains(respuesta, '>Inicio</h1>')

    def test_estado_vacio_de_stock_explica_en_una_linea(self):
        _, dueno = crear_empresa_con_dueno('tienda-vacia')
        respuesta = self.inicio(dueno)
        self.assertContains(respuesta, 'Todo el inventario tiene stock suficiente')
        self.assertContains(respuesta, 'Aquí aparecerán los productos que se estén acabando.')

    def test_plan_sin_ventas_sigue_sin_cifras_de_ventas(self):
        empresa, dueno = crear_empresa_con_dueno('solo-tienda-vida', plan=plan_con_modulos('tienda'))
        cliente = Cliente.objects.create(nombre='Luis', ruc_cedula='1798765432')
        cliente.empresas.add(empresa)
        Venta.objects.create(empresa=empresa, cliente=cliente, total=Decimal('987.65'))
        respuesta = self.inicio(dueno)
        self.assertIsNone(respuesta.context['resumen'])
        self.assertIsNone(respuesta.context['utilidad_mes'])
        self.assertNotContains(respuesta, '987')
        self.assertNotContains(respuesta, 'Nueva venta')

    def test_enlaza_inicio_css_y_respeta_reduccion_de_movimiento(self):
        _, dueno = crear_empresa_con_dueno('tienda-css')
        respuesta = self.inicio(dueno)
        self.assertContains(respuesta, 'css/inicio.css')
        ruta = finders.find('css/inicio.css')
        self.assertIsNotNone(ruta)
        with open(ruta, encoding='utf-8') as archivo:
            css = archivo.read()
        guarda = '@media (prefers-reduced-motion: no-preference)'
        self.assertIn(guarda, css)
        # Toda animación y transición vive dentro de esa guarda: antes de ella no hay ninguna.
        fuera = css.split(guarda, 1)[0]
        for palabra in ('animation', 'transition', 'transform'):
            with self.subTest(palabra=palabra):
                self.assertNotIn(palabra, fuera)


class DetallesFinalesTests(TestCase):
    def test_sin_ventas_en_el_plan_no_hay_tarjetas_de_ventas_vacias(self):
        from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
        _, dueno = crear_empresa_con_dueno('inicio-sin-ventas', plan=plan_con_modulos('productos', 'clientes'))
        dueno.profile.onboarding_completado = True
        dueno.profile.save(update_fields=['onboarding_completado'])
        self.client.force_login(dueno)
        html = self.client.get(reverse('dashboard_tenant')).content.decode()
        self.assertNotIn('inicio-kpis', html)
        self.assertNotIn('Vendido hoy', html)

    def test_la_variacion_se_lee_tambien_sin_ver_el_color(self):
        from django.template.loader import render_to_string
        self.assertIn('visually-hidden">Sube', render_to_string('dashboard/_delta.html', {'v': 12.5}))
        self.assertIn('visually-hidden">Baja', render_to_string('dashboard/_delta.html', {'v': -3}))
