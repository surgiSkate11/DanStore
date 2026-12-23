"""El superadmin no entra a las pantallas del negocio (odd/tasks/superadmin-fuera-de-tenant.md, S1-S4).

Cualquier vista protegida con `requiere_modulo` o `requiere_rol_dueño` redirige al superadmin a
`dashboard_saas`, tanto en GET como en POST, y no ejecuta nada. Dueños y empleados no cambian.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.models import Empresa
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from sorteos.models import Sorteo
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
from ventas.models import Venta

CLAVE = 'Clave-prueba-123'

# Nombre de la URL de una pantalla representativa por módulo / decorador.
PANTALLAS = [
    'crear_venta',            # requiere_modulo('ventas', 'crear')
    'lista_ventas',           # requiere_modulo('ventas', 'ver')
    'panel_pedidos',          # requiere_modulo('ventas', 'ver') en views_panel_pedidos
    'lista_productos',        # requiere_modulo('productos', 'ver')
    'crear_producto',         # requiere_modulo('productos', 'crear')
    'sincronizar_sheets',     # requiere_modulo('productos', 'crear') en sheets_sync
    'lista_clientes',         # requiere_modulo('clientes')
    'crear_cliente',          # requiere_modulo('clientes', 'crear')
    'generar_catalogo',       # requiere_modulo('catalogos')
    'lista_sorteos',          # requiere_modulo('sorteos')
    'crear_sorteo',           # requiere_modulo('sorteos', 'crear')
    'configuracion_tienda',   # requiere_modulo('tienda', 'editar')
    'cuentas_bancarias',      # requiere_modulo('tienda', 'editar')
    'datos_tienda',           # requiere_modulo('tienda', 'editar')
    'tenant_reportes',        # requiere_modulo('reportes')
    'configuracion_inicial',  # requiere_rol_dueño
    'lista_roles',            # requiere_rol_dueño
    'lista_empleados',        # requiere_rol_dueño
    'reportar_transferencia', # requiere_rol_dueño
]


class SuperadminFueraDelNegocioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-sa')
        cls.root = User.objects.create_superuser('root_fuera', 'root@example.com', CLAVE)

    def conteos(self):
        return (
            Venta.objects.count(), Producto.objects.count(), Cliente.objects.count(), Sorteo.objects.count(),
            Empresa.objects.count(), RolEmpresa.objects.count(), UserProfile.objects.count(),
            User.objects.count(),
        )

    def test_get_del_superadmin_va_al_panel_saas_en_cada_modulo(self):
        self.client.force_login(self.root)
        for nombre in PANTALLAS:
            with self.subTest(url=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)

    def test_post_del_superadmin_va_al_panel_saas_y_no_crea_nada(self):
        self.client.force_login(self.root)
        antes = self.conteos()
        for nombre in PANTALLAS:
            with self.subTest(url=nombre):
                respuesta = self.client.post(reverse(nombre), {
                    'nombre': 'Intruso', 'ruc_cedula': '1111111111', 'productos': ['1'],
                    'factura_sin_datos': '1', 'metodo_pago': 'efectivo', 'titulo': 'Intruso',
                })
                self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)
        self.assertEqual(self.conteos(), antes)

    def test_la_pantalla_con_un_id_tampoco_se_abre(self):
        """Una pantalla con pk redirige antes de buscar el objeto (no da 404)."""
        self.client.force_login(self.root)
        for nombre in ('detalle_cliente', 'editar_cliente', 'cuenta_bancaria_editar'):
            with self.subTest(url=nombre):
                respuesta = self.client.get(reverse(nombre, args=[99999]))
                self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)
        respuesta = self.client.post(reverse('panel_pedido_accion', args=[99999, 'avanzar']))
        self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)

    def test_los_endpoints_ajax_tampoco_ejecutan_para_el_superadmin(self):
        self.client.force_login(self.root)
        antes = self.conteos()
        for nombre, metodo in (('api_buscar_productos', 'get'),
                               ('contar_productos_catalogo', 'get'), ('api_crear_tipo_producto', 'post')):
            with self.subTest(url=nombre):
                respuesta = getattr(self.client, metodo)(reverse(nombre))
                self.assertRedirects(respuesta, reverse('dashboard_saas'), fetch_redirect_response=False)
        self.assertEqual(self.conteos(), antes)

    def test_sin_sesion_sigue_yendo_al_login(self):
        for nombre in ('lista_ventas', 'configuracion_inicial', 'tenant_reportes'):
            with self.subTest(url=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn('login', respuesta['Location'])


class PanelSaasDelSuperadminSigueFuncionandoTests(TestCase):
    """S4: el panel SaaS no usa los decoradores del negocio."""

    def test_el_superadmin_abre_su_panel_y_sus_listas(self):
        root = User.objects.create_superuser('root_saas', 'root@example.com', CLAVE)
        self.client.force_login(root)
        for nombre in ('dashboard_saas', 'saas_empresas', 'saas_tickets', 'saas_pagos', 'saas_control_panel'):
            with self.subTest(url=nombre):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)


class DuenosYEmpleadosNoCambianTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-dueno')
        cls.dueno.profile.onboarding_completado = True
        cls.dueno.profile.save()

    def _empleado(self, modulo, permisos):
        cargo = RolEmpresa.objects.create(
            empresa=self.empresa, nombre=f'Cargo {modulo}', permisos_detallados=permisos,
        )
        mod, _ = ModuloSaaS.objects.get_or_create(codigo=modulo, defaults={'nombre': modulo.title()})
        cargo.modulos_permitidos.add(mod)
        user = User.objects.create_user(username=f'emp_{modulo}', password=CLAVE)
        UserProfile.objects.update_or_create(user=user, defaults={
            'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo, 'onboarding_completado': True})
        return user

    def test_el_dueno_abre_cada_pantalla_del_negocio(self):
        self.client.force_login(self.dueno)
        for nombre in ('lista_ventas', 'lista_productos', 'lista_clientes', 'lista_sorteos',
                       'tenant_reportes', 'configuracion_tienda', 'lista_roles', 'lista_empleados'):
            with self.subTest(url=nombre):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)

    def test_el_empleado_con_el_modulo_abre_la_pantalla(self):
        self.client.force_login(self._empleado('ventas', {'ventas': ['ver']}))
        self.assertEqual(self.client.get(reverse('lista_ventas')).status_code, 200)

    def test_el_empleado_sin_el_modulo_recibe_403(self):
        self.client.force_login(self._empleado('clientes', {'clientes': ['ver']}))
        self.assertEqual(self.client.get(reverse('lista_ventas')).status_code, 403)

    def test_el_empleado_sin_permiso_de_la_accion_recibe_403(self):
        self.client.force_login(self._empleado('ventas', {'ventas': ['ver']}))
        self.assertEqual(self.client.get(reverse('crear_venta')).status_code, 403)

    def test_el_empleado_no_entra_a_pantallas_solo_del_dueno(self):
        self.client.force_login(self._empleado('ventas', {'ventas': ['ver']}))
        self.assertEqual(self.client.get(reverse('lista_roles')).status_code, 403)
