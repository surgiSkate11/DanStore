"""Panel del día (Sprint 2, 4.4): tablero de pedidos de hoy y umbral de poco stock por negocio.

Cubre S1-S7 de odd/tasks/sprint-2-panel-del-dia.md: columnas por estado, aislamiento entre
empresas, quién ve el tablero y el umbral que elige cada negocio.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes.models import Cliente
from dashboard import estadisticas as est
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
from ventas.models import Venta

CLAVE = 'Clave-prueba-123'


class PanelDiaBase(TestCase):
    def setUp(self):
        # «Hoy» fijo a mediodía: con la hora real, entre 00:00 y 00:30 un pedido de «hace 30 min» cae en el día anterior.
        mediodia = timezone.localtime(timezone.now()).replace(hour=12, minute=0, second=0, microsecond=0)
        reloj = mock.patch('django.utils.timezone.now', return_value=mediodia)
        reloj.start()
        self.addCleanup(reloj.stop)
        self.empresa, self.dueno = crear_empresa_con_dueno('tienda-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('tienda-b')
        self.cliente = Cliente.objects.create(nombre='Ana Pérez', ruc_cedula='1111111111')
        self.cliente_b = Cliente.objects.create(nombre='Zoe Ajena', ruc_cedula='2222222222')
        for usuario in (self.dueno, self.dueno_otra):
            usuario.profile.onboarding_completado = True
            usuario.profile.save(update_fields=['onboarding_completado'])
        self.client.force_login(self.dueno)

    def pedido(self, estado, total='10.00', empresa=None, cliente=None, canal='tienda', fecha=None, entrega=None):
        return Venta.objects.create(
            empresa=empresa or self.empresa, cliente=cliente or self.cliente, estado=estado,
            total=Decimal(total), canal=canal, fecha_hora_entrega=entrega,
            fecha=fecha or timezone.now(),
        )

    def columnas(self, resp):
        return {c['codigo']: c for c in resp.context['tablero_pedidos']}

    def empleado(self, modulo, permisos=None):
        mod, _ = ModuloSaaS.objects.get_or_create(codigo=modulo, defaults={'nombre': modulo.title()})
        cargo = RolEmpresa.objects.create(
            empresa=self.empresa, nombre=f'Cargo {modulo}',
            permisos_detallados=permisos if permisos is not None else {modulo: ['ver']},
        )
        cargo.modulos_permitidos.add(mod)
        user = User.objects.create_user(username=f'emp_{modulo}', password=CLAVE)
        UserProfile.objects.update_or_create(user=user, defaults={
            'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo, 'onboarding_completado': True})
        return user


class TableroPedidosDeHoyTests(PanelDiaBase):
    def test_cada_pedido_aparece_en_su_columna(self):
        p1 = self.pedido('pendiente_pago', '11.50')
        p2 = self.pedido('pagado', '20.00')
        p3 = self.pedido('en_preparacion', '30.00')
        p4 = self.pedido('listo', '40.00')

        resp = self.client.get(reverse('dashboard_tenant'))

        self.assertEqual(resp.status_code, 200)
        columnas = resp.context['tablero_pedidos']
        self.assertEqual(
            [(c['codigo'], c['etiqueta']) for c in columnas],
            [('pendiente_pago', 'Por pagar'), ('pagado', 'Pagado'),
             ('en_preparacion', 'En preparación'), ('listo', 'Listo'), ('en_camino', 'En camino')],  # Tienda T4b
        )
        por_codigo = self.columnas(resp)
        for codigo, pedido in (('pendiente_pago', p1), ('pagado', p2), ('en_preparacion', p3), ('listo', p4)):
            col = por_codigo[codigo]
            self.assertEqual(col['cantidad'], 1)
            self.assertEqual(col['total'], pedido.total)
            self.assertEqual([t['id'] for t in col['tarjetas']], [pedido.pk])
        for texto in ('Por pagar', 'Pagado', 'En preparación', 'Listo', 'Ana Pérez', '$11.50'):
            self.assertContains(resp, texto)

    def test_la_tarjeta_enlaza_al_panel_filtrado_por_estado(self):
        self.pedido('pagado')
        resp = self.client.get(reverse('dashboard_tenant'))
        enlace = f"{reverse('panel_pedidos')}?estado=pagado"
        self.assertEqual(self.columnas(resp)['pagado']['tarjetas'][0]['url'], enlace)
        self.assertContains(resp, enlace)

    def test_no_entran_ayer_ni_completadas_ni_anuladas_ni_mostrador(self):
        ayer = timezone.now() - timedelta(days=1, hours=1)
        self.pedido('pagado', fecha=ayer)
        self.pedido('completada')
        self.pedido('anulada')
        self.pedido('pagado', canal='mostrador')

        resp = self.client.get(reverse('dashboard_tenant'))

        for col in resp.context['tablero_pedidos']:
            self.assertEqual(col['cantidad'], 0, col['codigo'])
            self.assertEqual(col['tarjetas'], [])
            self.assertEqual(col['total'], Decimal('0'))

    def test_pedido_de_whatsapp_tambien_entra(self):
        self.pedido('listo', canal='whatsapp')
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(self.columnas(resp)['listo']['cantidad'], 1)

    def test_hoy_es_el_dia_local_de_guayaquil(self):
        tz = ZoneInfo('America/Guayaquil')
        ahora = datetime(2026, 3, 15, 22, 0, tzinfo=tz)  # ya es 16 en UTC, pero sigue siendo 15 en Guayaquil
        self.pedido('pagado', fecha=datetime(2026, 3, 15, 0, 5, tzinfo=tz))
        self.pedido('pagado', fecha=datetime(2026, 3, 14, 23, 55, tzinfo=tz))
        self.pedido('pagado', fecha=datetime(2026, 3, 15, 21, 0, tzinfo=tz))
        columnas = {c['codigo']: c for c in est.pedidos_de_hoy_por_estado(self.empresa, ahora)}
        self.assertEqual(columnas['pagado']['cantidad'], 2)

    def test_columna_vacia_muestra_texto_corto(self):
        self.pedido('pagado')
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertContains(resp, 'Sin pedidos')

    def test_tarjeta_muestra_hora_de_entrega_si_la_tiene(self):
        entrega = timezone.now().replace(hour=15, minute=30, second=0, microsecond=0)
        self.pedido('pagado', entrega=entrega)
        resp = self.client.get(reverse('dashboard_tenant'))
        tarjeta = self.columnas(resp)['pagado']['tarjetas'][0]
        self.assertEqual(tarjeta['entrega'], timezone.localtime(entrega))
        self.assertContains(resp, 'Entrega')

    def test_cada_columna_muestra_un_maximo_de_tarjetas_y_cuenta_el_resto(self):
        for _ in range(est.MAX_TARJETAS_POR_COLUMNA + 3):
            self.pedido('pagado', '2.00')
        resp = self.client.get(reverse('dashboard_tenant'))
        col = self.columnas(resp)['pagado']
        self.assertEqual(col['cantidad'], est.MAX_TARJETAS_POR_COLUMNA + 3)
        self.assertEqual(col['total'], Decimal('2.00') * (est.MAX_TARJETAS_POR_COLUMNA + 3))
        self.assertEqual(len(col['tarjetas']), est.MAX_TARJETAS_POR_COLUMNA)
        self.assertEqual(col['restantes'], 3)
        self.assertContains(resp, 'y 3 más')

    def test_mas_recientes_primero(self):
        ahora = timezone.now()
        viejo = self.pedido('pagado', fecha=ahora - timedelta(minutes=30))
        nuevo = self.pedido('pagado', fecha=ahora - timedelta(minutes=5))
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual([t['id'] for t in self.columnas(resp)['pagado']['tarjetas']], [nuevo.pk, viejo.pk])


class AislamientoDelTableroTests(PanelDiaBase):
    def test_los_pedidos_de_otra_empresa_nunca_aparecen(self):
        propio = self.pedido('pagado', '12.00')
        for estado in ('pendiente_pago', 'pagado', 'en_preparacion', 'listo'):
            self.pedido(estado, '777.77', empresa=self.otra, cliente=self.cliente_b)

        resp = self.client.get(reverse('dashboard_tenant'))

        columnas = self.columnas(resp)
        self.assertEqual(sum(c['cantidad'] for c in columnas.values()), 1)
        self.assertEqual([t['id'] for t in columnas['pagado']['tarjetas']], [propio.pk])
        self.assertEqual(columnas['pagado']['total'], Decimal('12.00'))
        self.assertNotContains(resp, 'Zoe Ajena')
        self.assertNotContains(resp, '777.77')

    def test_la_otra_empresa_ve_solo_lo_suyo(self):
        self.pedido('pagado', '12.00')
        ajeno = self.pedido('listo', '55.00', empresa=self.otra, cliente=self.cliente_b)
        self.client.force_login(self.dueno_otra)

        resp = self.client.get(reverse('dashboard_tenant'))

        columnas = self.columnas(resp)
        self.assertEqual(sum(c['cantidad'] for c in columnas.values()), 1)
        self.assertEqual([t['id'] for t in columnas['listo']['tarjetas']], [ajeno.pk])
        self.assertNotContains(resp, 'Ana Pérez')

    def test_funcion_de_estadisticas_filtra_por_empresa(self):
        self.pedido('pagado', empresa=self.otra, cliente=self.cliente_b)
        columnas = est.pedidos_de_hoy_por_estado(self.empresa)
        self.assertEqual(sum(c['cantidad'] for c in columnas), 0)


class QuienVeElTableroTests(PanelDiaBase):
    def test_la_guarda_coincide_con_el_panel_de_pedidos(self):
        """El tablero se muestra exactamente a quien puede abrir el panel de pedidos."""
        casos = [
            (['ventas'], {'ventas': ['ver']}), (['ventas'], {'ventas': ['crear']}), (['ventas'], {}),
            (['ventas'], {'productos': ['ver']}), (['ventas'], {'ventas': []}),
            (['productos'], {'ventas': ['ver']}), (['VENTAS'], {'ventas': ['ver']}),
        ]
        for i, (modulos, permisos) in enumerate(casos):
            cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre=f'Cargo {i}', permisos_detallados=permisos)
            for codigo in modulos:
                modulo, _ = ModuloSaaS.objects.get_or_create(codigo=codigo, defaults={'nombre': codigo})
                cargo.modulos_permitidos.add(modulo)
            usuario = User.objects.create_user(username=f'paridad{i}', password=CLAVE)
            UserProfile.objects.update_or_create(user=usuario, defaults={
                'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo, 'onboarding_completado': True})
            self.client.force_login(usuario)
            ve_tablero = self.client.get(reverse('dashboard_tenant')).context['puede_ver_pedidos']
            abre_panel = self.client.get(reverse('panel_pedidos')).status_code == 200
            self.assertEqual(ve_tablero, abre_panel, (modulos, permisos))

    def test_el_dueno_ve_el_tablero(self):
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertTrue(resp.context['puede_ver_pedidos'])
        self.assertIn('tablero_pedidos', resp.context)
        self.assertContains(resp, 'Pedidos de hoy')

    def test_empleado_con_modulo_ventas_ve_el_tablero(self):
        self.pedido('pagado')
        self.client.force_login(self.empleado('ventas'))
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.columnas(resp)['pagado']['cantidad'], 1)

    def test_empleado_sin_modulo_ventas_no_recibe_tablero_ni_datos(self):
        self.pedido('pagado')
        self.client.force_login(self.empleado('productos', {'productos': ['ver']}))
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['puede_ver_pedidos'])
        self.assertNotIn('tablero_pedidos', resp.context)
        self.assertNotContains(resp, 'Ana Pérez')
        self.assertNotContains(resp, 'Pedidos de hoy')

    def test_empleado_con_ventas_pero_sin_permiso_ver_no_recibe_tablero(self):
        self.pedido('pagado')
        self.client.force_login(self.empleado('ventas', {'ventas': ['crear']}))
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertFalse(resp.context['puede_ver_pedidos'])
        self.assertNotIn('tablero_pedidos', resp.context)

    def test_empleado_sin_cargo_no_recibe_tablero(self):
        user = User.objects.create_user(username='sincargo', password=CLAVE)
        UserProfile.objects.update_or_create(user=user, defaults={
            'empresa': self.empresa, 'rol': 'employee', 'onboarding_completado': True})
        self.client.force_login(user)
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertFalse(resp.context['puede_ver_pedidos'])
        self.assertNotIn('tablero_pedidos', resp.context)


class UmbralDePocoStockTests(PanelDiaBase):
    def setUp(self):
        super().setUp()
        self.tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')

    def producto(self, nombre, stock, empresa=None):
        return Producto.objects.create(
            empresa=empresa or self.empresa, nombre=nombre, tipo_producto=self.tipo,
            precio=Decimal('1'), stock=stock, estado='disponible',
        )

    def test_por_defecto_es_2(self):
        self.assertEqual(self.empresa.umbral_stock_bajo, 2)
        self.producto('Justo', 2)
        self.producto('Sobra', 3)
        self.assertEqual([p['nombre'] for p in est.productos_stock_bajo(self.empresa)], ['Justo'])
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertContains(resp, 'Productos con 2 unidades o menos')
        self.assertEqual(resp.context['umbral_stock_bajo'], 2)

    def test_con_umbral_5_un_producto_con_stock_4_aparece_y_el_texto_dice_5(self):
        self.producto('Cuatro', 4)
        self.empresa.umbral_stock_bajo = 5
        self.empresa.save(update_fields=['umbral_stock_bajo'])

        resp = self.client.get(reverse('dashboard_tenant'))

        self.assertEqual([p['nombre'] for p in resp.context['stock_bajo']], ['Cuatro'])
        self.assertContains(resp, 'Productos con 5 unidades o menos')
        self.assertNotContains(resp, 'Productos con 2 unidades o menos')

    def test_umbral_de_1_usa_singular(self):
        self.empresa.umbral_stock_bajo = 1
        self.empresa.save(update_fields=['umbral_stock_bajo'])
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertContains(resp, 'Productos con 1 unidad o menos')

    def test_el_umbral_de_otra_empresa_no_afecta(self):
        self.otra.umbral_stock_bajo = 50
        self.otra.save(update_fields=['umbral_stock_bajo'])
        self.producto('Cuatro', 4)
        self.producto('Cuatro ajeno', 4, empresa=self.otra)
        self.assertEqual(est.productos_stock_bajo(self.empresa), [])
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(resp.context['stock_bajo'], [])
        self.assertContains(resp, 'Productos con 2 unidades o menos')

    def test_el_umbral_explicito_sigue_mandando_sobre_el_de_la_empresa(self):
        self.producto('Cuatro', 4)
        self.assertEqual([p['nombre'] for p in est.productos_stock_bajo(self.empresa, umbral=4)], ['Cuatro'])


class EnCaminoEnElTableroTests(PanelDiaBase):
    def test_un_pedido_en_camino_aparece_en_su_columna(self):
        # Verificación de la rama tienda (defecto 1): el estado nuevo no desaparece del tablero de hoy.
        self.pedido('en_camino')
        resp = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(self.columnas(resp)['en_camino']['cantidad'], 1)
