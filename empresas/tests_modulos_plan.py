"""Lote 3a: los módulos se rigen por el plan de la empresa, en el backend y en el menú (S1-S5)."""
from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase
from django.urls import reverse

from clientes.models import Cliente
from usuarios.context_processors import vocabulario
from usuarios.models import RolEmpresa, UserProfile
from ventas.models import Venta

from .modulos import empresa_tiene_modulo, modulos_del_plan
from .testing import crear_empresa_con_dueno, plan_con_modulos

AVISO = "Tu plan no incluye el módulo"


class ReglaDelPlanTests(TestCase):
    def test_sin_suscripcion_no_hay_modulos(self):
        empresa, _ = crear_empresa_con_dueno('sin-suscripcion', suscripcion=False)
        self.assertEqual(modulos_del_plan(empresa), set())
        self.assertFalse(empresa_tiene_modulo(empresa, 'ventas'))

    def test_el_plan_define_los_modulos(self):
        empresa, _ = crear_empresa_con_dueno('basico', plan=plan_con_modulos('ventas', 'productos'))
        self.assertEqual(modulos_del_plan(empresa), {'ventas', 'productos'})
        self.assertTrue(empresa_tiene_modulo(empresa, 'VENTAS'))
        self.assertFalse(empresa_tiene_modulo(empresa, 'sorteos'))


class DuenoLimitadoPorElPlanTests(TestCase):
    """S2: el dueño ya no entra a un módulo que su plan no incluye, aunque escriba la URL."""

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('plan-basico', plan=plan_con_modulos('ventas', 'productos'))
        self.client.force_login(self.dueno)

    def test_pagina_fuera_del_plan_avisa_con_un_toast_y_vuelve_al_panel(self):
        respuesta = self.client.get(reverse('lista_sorteos'), follow=True)
        self.assertEqual(respuesta.status_code, 200)
        avisos = [m.message for m in respuesta.context['messages']]
        self.assertEqual(len(avisos), 1)
        self.assertIn(AVISO, avisos[0])

    def test_la_vista_fuera_del_plan_no_se_ejecuta(self):
        respuesta = self.client.get(reverse('lista_sorteos'))
        self.assertRedirects(respuesta, reverse('dashboard_router'), fetch_redirect_response=False)

    def test_exportacion_fuera_del_plan_se_bloquea(self):
        respuesta = self.client.get(reverse('exportar_clientes_csv'))
        self.assertRedirects(respuesta, reverse('dashboard_router'), fetch_redirect_response=False)
        self.assertNotEqual(respuesta.get('Content-Type', ''), 'text/csv')

    def test_post_fuera_del_plan_no_crea_nada(self):
        antes = Cliente.objects.count()
        respuesta = self.client.post(reverse('crear_cliente'), {'nombre': 'Ana', 'apellido': 'Paz'})
        self.assertRedirects(respuesta, reverse('dashboard_router'), fetch_redirect_response=False)
        self.assertEqual(Cliente.objects.count(), antes)

    def test_ajax_fuera_del_plan_responde_json(self):
        otra, dueno_otra = crear_empresa_con_dueno('plan-sin-ventas', plan=plan_con_modulos('productos'))
        self.client.force_login(dueno_otra)
        respuesta = self.client.get(reverse('api_buscar_productos'), {'q': 'pan'},
                                    HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()['success'], False)
        self.assertIn(AVISO, respuesta.json()['error'])

    def test_ajax_con_accept_json_tambien_recibe_json(self):
        _, dueno = crear_empresa_con_dueno('plan-sin-ventas-json', plan=plan_con_modulos('productos'))
        self.client.force_login(dueno)
        respuesta = self.client.get(reverse('api_buscar_productos'), {'q': 'pan'}, HTTP_ACCEPT='application/json')
        self.assertEqual(respuesta.status_code, 403)
        self.assertIn(AVISO, respuesta.json()['error'])

    def test_un_modulo_del_plan_sigue_funcionando(self):
        self.assertEqual(self.client.get(reverse('api_buscar_productos'), {'q': 'pan'}).status_code, 200)


class PanelDelDiaSegunElPlanTests(TestCase):
    """El tablero de pedidos del panel de inicio sigue la misma regla que el módulo ventas."""

    def puede_ver_pedidos(self, plan):
        _, dueno = crear_empresa_con_dueno(f'panel-{plan.pk}', plan=plan)
        self.client.force_login(dueno)
        return self.client.get(reverse('dashboard_tenant')).context['puede_ver_pedidos']

    def test_sin_ventas_en_el_plan_no_se_ofrece_el_tablero_de_pedidos(self):
        self.assertFalse(self.puede_ver_pedidos(plan_con_modulos('productos')))

    def test_con_ventas_en_el_plan_se_ofrece_el_tablero_de_pedidos(self):
        self.assertTrue(self.puede_ver_pedidos(plan_con_modulos('ventas')))


class EmpleadoLimitadoPorElPlanTests(TestCase):
    """S3: el empleado usa los módulos de su cargo que el plan incluye, y el menú lo refleja."""

    def setUp(self):
        self.empresa, _ = crear_empresa_con_dueno('plan-empleado', plan=plan_con_modulos('clientes'))
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Cajero')
        cargo.modulos_permitidos.set(self.empresa.suscripcion.plan.modulos.all())
        cargo.modulos_permitidos.add(plan_con_modulos('sorteos', nombre='Solo sorteos').modulos.get())
        cargo.permisos_detallados = {'clientes': ['ver'], 'sorteos': ['ver']}
        cargo.save()
        self.empleado = User.objects.create_user('cajero_plan', None, 'Clave-prueba-123')
        UserProfile.objects.update_or_create(
            user=self.empleado, defaults={'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo})
        self.client.force_login(self.empleado)

    def test_modulo_del_cargo_que_el_plan_no_incluye_se_bloquea_con_aviso(self):
        respuesta = self.client.get(reverse('lista_sorteos'), follow=True)
        self.assertIn(AVISO, [m.message for m in respuesta.context['messages']][0])

    def test_modulo_que_el_cargo_no_tiene_sigue_siendo_403_de_cargo(self):
        # el plan incluye 'productos' pero el cargo no: es un tema de cargo, no de plan
        self.empresa.suscripcion.plan.modulos.add(plan_con_modulos('productos', nombre='Prod').modulos.get())
        self.assertEqual(self.client.get(reverse('lista_productos')).status_code, 403)

    def test_modulo_del_cargo_y_del_plan_se_permite(self):
        self.assertEqual(self.client.get(reverse('lista_clientes')).status_code, 200)

    def test_el_menu_solo_muestra_los_modulos_del_cargo_que_el_plan_incluye(self):
        request = RequestFactory().get('/')
        request.user = self.empleado
        contexto = vocabulario(request)
        self.assertEqual(contexto['modulos_permitidos'], {'clientes'})
        self.assertNotIn('sorteos', contexto['permisos'])

    def test_el_menu_del_dueno_sin_suscripcion_no_muestra_modulos(self):
        _, dueno = crear_empresa_con_dueno('sin-plan-menu', suscripcion=False)
        request = RequestFactory().get('/')
        request.user = dueno
        self.assertEqual(vocabulario(request)['modulos_permitidos'], set())


class TiendaPublicaSegunElPlanTests(TestCase):
    """S4: sin el módulo tienda, la tienda pública no recibe pedidos."""

    def test_sin_modulo_tienda_la_tienda_se_muestra_no_disponible(self):
        empresa, _ = crear_empresa_con_dueno('sin-tienda', plan=plan_con_modulos('ventas'))
        respuesta = self.client.get(reverse('tienda_publica', args=[empresa.slug]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context['suspendida'])

    def test_sin_modulo_tienda_no_se_crea_ningun_pedido(self):
        empresa, _ = crear_empresa_con_dueno('sin-tienda-pedido', plan=plan_con_modulos('ventas'))
        respuesta = self.client.post(reverse('pedido_crear', args=[empresa.slug]), {'nombre': 'Ana'})
        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(Venta.objects.exists())

    def test_con_modulo_tienda_la_tienda_esta_abierta(self):
        empresa, _ = crear_empresa_con_dueno('con-tienda')
        respuesta = self.client.get(reverse('tienda_publica', args=[empresa.slug]))
        self.assertFalse(respuesta.context['suspendida'])


class SuperadminSinCambiosTests(TestCase):
    def test_superadmin_sigue_yendo_al_panel_saas(self):
        superadmin = User.objects.create_superuser('raiz_plan', 'r@example.com', 'Clave-prueba-123')
        self.client.force_login(superadmin)
        self.assertRedirects(self.client.get(reverse('lista_sorteos')), reverse('dashboard_saas'),
                             fetch_redirect_response=False)


class TableroSoloConModulosDelPlanTests(TestCase):
    """Verificación independiente (defecto 1): el tablero no muestra datos de módulos fuera del plan."""

    def test_sin_ventas_productos_ni_clientes_el_tablero_no_trae_esas_cifras(self):
        from decimal import Decimal as D

        from clientes.models import Cliente
        from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
        from productos.models import Producto
        from ventas.models import Venta

        empresa, dueno = crear_empresa_con_dueno('solo-tienda', plan=plan_con_modulos('tienda'))
        Producto.objects.create(empresa=empresa, nombre='Pan', precio=D('1.00'), stock=1, estado='disponible')
        cliente = Cliente.objects.create(nombre='Ana', ruc_cedula='1712345678')
        cliente.empresas.add(empresa)
        Venta.objects.create(empresa=empresa, cliente=cliente, total=D('987.65'))
        self.client.force_login(dueno)
        respuesta = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(respuesta.status_code, 200)
        contexto = respuesta.context
        self.assertIsNone(contexto['resumen'])
        self.assertIsNone(contexto['utilidad_mes'])
        self.assertEqual((contexto['productos_activos'], contexto['nuevos_clientes']), (None, None))
        self.assertEqual(list(contexto['stock_bajo']), [])
        self.assertEqual((contexto['acumulado_json'], contexto['estados_json']), ({}, []))
        self.assertNotIn('987', respuesta.content.decode())

    def test_menu_y_backend_coinciden_con_codigos_en_mayuscula(self):
        from empresas.models import Plan
        from empresas.testing import crear_empresa_con_dueno
        from usuarios.models import ModuloSaaS

        ModuloSaaS.objects.filter(codigo__iexact='clientes').delete()
        plan = Plan.objects.create(nombre='Mayúsculas')
        plan.modulos.add(ModuloSaaS.objects.create(codigo='Clientes', nombre='Clientes'))
        empresa, dueno = crear_empresa_con_dueno('mayus', plan=plan)
        self.client.force_login(dueno)
        respuesta = self.client.get(reverse('lista_clientes'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('clientes', respuesta.context['modulos_permitidos'])
