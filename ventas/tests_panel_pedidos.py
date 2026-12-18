"""Sprint 1 / T5 (3.14.0): panel de pedidos del dueño y sus acciones (S7, S8, S9, S14).

Los comprobantes se guardan en un MEDIA_ROOT temporal (ver `ComprobanteBase`); nunca se usa Cloudinary.
SQLite no emite FOR UPDATE: el orden de los bloqueos se verifica espiando `select_for_update`.
"""
from decimal import Decimal
from unittest import mock

import random

from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.db.models import QuerySet
from django.forms import modelform_factory
from django.test import Client
from django.urls import reverse

from empresas.models import Plan
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
from ventas.models import ComprobantePago, DetalleVenta, Venta
from ventas.pedidos import (
    ACCIONES_PEDIDO, ESTADOS_CON_STOCK_RETENIDO, TRANSICIONES_PEDIDO, acciones_disponibles, ultimo_comprobante,
)
from ventas.tests_comprobante import ComprobanteBase, archivo

CLAVE = 'Clave-prueba-123'
ACCIONES = ('confirmar_pago', 'rechazar_pago', 'aceptar_efectivo', 'avanzar', 'despachar', 'cancelar')


class PanelBase(ComprobanteBase):
    """Pedido por transferencia de $5.00 (total 5.75) con su comprobante subido por el cliente y el dueño con sesión."""

    def setUp(self):
        super().setUp()
        # El cliente sube su foto sin sesión (como en la tienda pública) y después entra el dueño.
        self.assertEqual(self.subir(monto='5.75').status_code, 302)
        self.client.force_login(self.dueno)
        self.url_panel = reverse('panel_pedidos')

    # ── ayudas ──
    def url_accion(self, accion, venta=None):
        return reverse('panel_pedido_accion', args=[(venta or self.venta).id, accion])

    def datos_de_formulario(self, venta=None):
        """Lo que envía el formulario del panel: el estado y el comprobante que el dueño tenía en pantalla."""
        venta = Venta.objects.filter(pk=(venta or self.venta).pk).first()
        if venta is None:
            return {}
        comprobante = ultimo_comprobante(venta)
        return {'estado_actual': venta.estado, 'comprobante_id': comprobante.pk if comprobante else ''}

    def accion(self, accion, venta=None, cliente=None, datos=None):
        """POST de una acción. Sin `datos`, envía el estado y el comprobante actuales (el dueño vio el panel al día)."""
        datos = self.datos_de_formulario(venta) if datos is None else datos
        return (cliente or self.client).post(self.url_accion(accion, venta), datos)

    def mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def stock(self, producto=None):
        return Producto.objects.get(pk=(producto or self.pan).pk).stock

    def estado(self, venta=None):
        return Venta.objects.get(pk=(venta or self.venta).pk).estado

    def poner_estado(self, estado, venta=None):
        Venta.objects.filter(pk=(venta or self.venta).pk).update(estado=estado)

    def pedido_efectivo(self):
        return self.crear_pedido(metodo_pago='efectivo')

    def pedido_de_otra_empresa(self):
        """Pedido por transferencia de otra empresa, con su comprobante pendiente."""
        otra, dueno_otra = crear_empresa_con_dueno('rival')
        from empresas.models import AjustesTienda
        AjustesTienda.objects.create(empresa=otra, exige_cuenta=False)  # pedido sin cuenta (Tienda T4a)
        producto = self.crear_producto(otra, 'Torta rival', '7.00', stock=4)
        url = reverse('pedido_crear', args=[otra.slug])
        respuesta = Client().post(url, self.datos(producto=producto), REMOTE_ADDR='203.0.113.99')
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get(empresa=otra)
        subida = reverse('comprobante_subir', args=[otra.slug, venta.token])
        Client().post(subida, {'monto_declarado': '8.05', 'imagen': archivo()}, REMOTE_ADDR='203.0.113.99')
        self.assertEqual(venta.comprobantes.count(), 1)
        return otra, venta, producto

    def espiar_bloqueos(self):
        bloqueados = []
        original = QuerySet.select_for_update

        def espia(queryset, *args, **kwargs):
            bloqueados.append(queryset.model)
            return original(queryset, *args, **kwargs)

        parche = mock.patch.object(QuerySet, 'select_for_update', espia)
        parche.start()
        self.addCleanup(parche.stop)
        return bloqueados

    def empleado(self, permisos, modulo='ventas'):
        mod, _ = ModuloSaaS.objects.get_or_create(codigo=modulo, defaults={'nombre': modulo})
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Cajero', permisos_detallados=permisos)
        cargo.modulos_permitidos.add(mod)
        user = User.objects.create_user(username='empleado1', password=CLAVE)
        UserProfile.objects.update_or_create(
            user=user, defaults={'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo})
        cliente = Client()
        cliente.login(username='empleado1', password=CLAVE)
        return cliente

    def assertSinCambios(self):
        """El pedido de la prueba sigue como nació: pendiente de pago, con su comprobante en revisión y el stock intacto."""
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.stock(), 10)
        self.assertEqual(self.venta.comprobantes.get().estado, 'pendiente')


class ListadoTests(PanelBase):
    """S7 y S9: el panel lista los pedidos de la empresa con su comprobante."""

    def test_el_panel_muestra_el_pedido_con_sus_datos_y_la_imagen_del_comprobante(self):
        respuesta = self.client.get(self.url_panel)
        self.assertEqual(respuesta.status_code, 200)
        comprobante = self.venta.comprobantes.get()
        for texto in (self.venta.numero_factura, 'María Pérez', '0991234567', 'Retiro', '23/11/2026', '15:00',
                      'Transferencia', '5.75', comprobante.imagen.url, 'Pendiente de pago'):
            self.assertContains(respuesta, texto)

    def test_el_panel_muestra_el_ultimo_comprobante_no_los_anteriores(self):
        ComprobantePago.objects.filter(pk=self.venta.comprobantes.get().pk).update(estado='rechazado')
        self.assertEqual(self.subir(monto='5.75').status_code, 302)
        viejo, nuevo = self.venta.comprobantes.order_by('id')
        respuesta = self.client.get(self.url_panel)
        self.assertContains(respuesta, nuevo.imagen.url)
        self.assertNotContains(respuesta, viejo.imagen.url)

    def test_por_defecto_muestra_los_pedidos_activos_y_se_filtra_por_estado(self):
        efectivo = self.pedido_efectivo()
        self.poner_estado('en_preparacion', efectivo)
        terminado = self.crear_pedido()
        self.poner_estado('completada', terminado)
        anulado = self.crear_pedido()
        self.poner_estado('anulada', anulado)

        defecto = self.client.get(self.url_panel)
        for venta, presente in ((self.venta, True), (efectivo, True), (terminado, False), (anulado, False)):
            self.assertEqual(venta.numero_factura in defecto.content.decode(), presente, venta.numero_factura)

        solo_prep = self.client.get(self.url_panel, {'estado': 'en_preparacion'}).content.decode()
        self.assertIn(efectivo.numero_factura, solo_prep)
        self.assertNotIn(self.venta.numero_factura, solo_prep)

        solo_completadas = self.client.get(self.url_panel, {'estado': 'completada'}).content.decode()
        self.assertIn(terminado.numero_factura, solo_completadas)
        self.assertNotIn(self.venta.numero_factura, solo_completadas)

        todas = self.client.get(self.url_panel, {'estado': 'todos'}).content.decode()
        for venta in (self.venta, efectivo, terminado, anulado):
            self.assertIn(venta.numero_factura, todas)

    def test_un_estado_desconocido_en_el_filtro_se_ignora(self):
        respuesta = self.client.get(self.url_panel, {'estado': 'inventado'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, self.venta.numero_factura)

    def test_el_panel_no_lista_ni_muestra_datos_de_otra_empresa(self):
        otra, venta_ajena, _ = self.pedido_de_otra_empresa()
        respuesta = self.client.get(self.url_panel, {'estado': 'todos'})
        cuerpo = respuesta.content.decode()
        self.assertIn(self.venta.numero_factura, cuerpo)
        self.assertNotIn('Torta rival', cuerpo)
        self.assertNotIn(venta_ajena.comprobantes.get().imagen.url, cuerpo)
        # El número es correlativo por empresa: el de la otra también es FAC-000001, así que se compara el nombre.
        self.assertEqual([v.pk for v in respuesta.context['pedidos']], [self.venta.pk])

    def test_las_ventas_de_mostrador_no_aparecen_en_el_panel(self):
        mostrador = Venta.objects.create(empresa=self.empresa, cliente=self.venta.cliente, nombre_cliente='Luis Mostrador')
        respuesta = self.client.get(self.url_panel, {'estado': 'todos'})
        self.assertNotContains(respuesta, 'Luis Mostrador')
        self.assertNotIn(mostrador.pk, [v.pk for v in respuesta.context['pedidos']])

    def test_el_pedido_en_efectivo_no_muestra_comprobante_y_ofrece_aceptar(self):
        efectivo = self.pedido_efectivo()
        respuesta = self.client.get(self.url_panel)
        self.assertContains(respuesta, self.url_accion('aceptar_efectivo', efectivo))
        self.assertNotContains(respuesta, self.url_accion('confirmar_pago', efectivo))

    def test_el_menu_tiene_el_enlace_a_pedidos_para_quien_tiene_el_modulo_ventas(self):
        modulo, _ = ModuloSaaS.objects.get_or_create(codigo='ventas', defaults={'nombre': 'Ventas'})
        plan = Plan.objects.create(nombre='Plan prueba')
        plan.modulos.add(modulo)
        self.empresa.suscripcion.plan = plan
        self.empresa.suscripcion.save()
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertContains(respuesta, f'href="{self.url_panel}"')


class ConfirmarPagoTests(PanelBase):
    """S7: confirmar el pago aprueba el comprobante, paga la venta y descuenta el stock."""

    def test_confirmar_aprueba_el_comprobante_paga_la_venta_y_descuenta_el_stock(self):
        respuesta = self.accion('confirmar_pago')
        self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
        self.venta.refresh_from_db()
        comprobante = self.venta.comprobantes.get()
        self.assertEqual(self.venta.estado, 'pagado')
        self.assertEqual(comprobante.estado, 'aprobado')
        self.assertEqual(comprobante.revisado_por, self.dueno)
        self.assertIsNotNone(comprobante.revisado_en)
        self.assertEqual(self.stock(), 9)
        self.assertEqual(Producto.objects.get(pk=self.pan.pk).estado, 'disponible')
        self.assertTrue(any('Pago confirmado' in m for m in self.mensajes(respuesta)))

    def test_confirmar_descuenta_una_unidad_por_fila_de_detalle(self):
        otro = self.crear_producto(self.empresa, 'Café', '2.50', stock=5)
        datos = self.datos(cantidad=3)
        datos[f'cantidad_{otro.id}'] = '2'
        self.assertEqual(self.enviar(datos).status_code, 201)
        venta = Venta.objects.latest('id')
        self.assertEqual(self.subir(monto='23.00', venta=venta).status_code, 302)
        self.accion('confirmar_pago', venta)
        self.assertEqual(self.estado(venta), 'pagado')
        self.assertEqual(self.stock(), 7)
        self.assertEqual(self.stock(otro), 3)

    def test_confirmar_el_ultimo_producto_lo_marca_vendido_y_cancelar_lo_deja_disponible(self):
        self.pan.stock = 1
        self.pan.save(update_fields=['stock'])
        self.accion('confirmar_pago')
        pan = Producto.objects.get(pk=self.pan.pk)
        self.assertEqual((pan.stock, pan.estado, pan.vendido_a), (0, 'vendido', 'María Pérez'))
        self.assertIsNone(Producto.error_estado_stock(pan.estado, pan.stock))
        self.accion('cancelar')
        pan.refresh_from_db()
        self.assertEqual((pan.stock, pan.estado, pan.vendido_a), (1, 'disponible', ''))
        self.assertIsNone(Producto.error_estado_stock(pan.estado, pan.stock))

    def test_sin_stock_suficiente_no_se_confirma_y_no_cambia_nada(self):
        otro = self.crear_producto(self.empresa, 'Café', '2.50', stock=5)
        datos = self.datos(cantidad=3)
        datos[f'cantidad_{otro.id}'] = '2'
        self.assertEqual(self.enviar(datos).status_code, 201)
        venta = Venta.objects.latest('id')
        self.assertEqual(self.subir(monto='23.00', venta=venta).status_code, 302)
        Producto.objects.filter(pk=self.pan.pk).update(stock=2)  # el pedido pide 3 panes
        respuesta = self.accion('confirmar_pago', venta)
        self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
        self.assertEqual(self.estado(venta), 'pendiente_pago')
        self.assertEqual(venta.comprobantes.get().estado, 'pendiente')
        self.assertIsNone(venta.comprobantes.get().revisado_por)
        self.assertEqual(self.stock(), 2)
        self.assertEqual(self.stock(otro), 5)
        mensajes = ' '.join(self.mensajes(respuesta))
        self.assertIn('Pan de yuca', mensajes)
        self.assertIn('stock', mensajes)

    def test_un_producto_agotado_tampoco_se_confirma(self):
        Producto.objects.filter(pk=self.pan.pk).update(stock=0, estado='vendido')
        respuesta = self.accion('confirmar_pago')
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.stock(), 0)
        self.assertIn('stock', ' '.join(self.mensajes(respuesta)))

    def test_confirmar_dos_veces_no_descuenta_dos_veces(self):
        self.accion('confirmar_pago')
        respuesta = self.accion('confirmar_pago')
        self.assertEqual(self.stock(), 9)
        self.assertEqual(self.estado(), 'pagado')
        self.assertTrue(self.mensajes(respuesta))

    def test_confirmar_bloquea_primero_los_productos_y_despues_la_venta(self):
        # Mismo orden que la venta de mostrador (productos y luego venta) para que no haya bloqueos cruzados.
        # SQLite no emite FOR UPDATE: la concurrencia real solo se puede probar en PostgreSQL.
        bloqueados = self.espiar_bloqueos()
        self.accion('confirmar_pago')
        self.assertIn(Venta, bloqueados)
        self.assertIn(Producto, bloqueados)
        self.assertLess(bloqueados.index(Producto), bloqueados.index(Venta))

    def test_si_los_productos_del_pedido_cambian_mientras_se_bloquea_la_accion_se_rechaza(self):
        otro = self.crear_producto(self.empresa, 'Café', '2.50', stock=5)
        original = QuerySet.select_for_update
        cambio = []

        def espia(queryset, *args, **kwargs):
            if queryset.model is Venta and not cambio:
                cambio.append(DetalleVenta.objects.create(venta=self.venta, producto=otro, precio_unitario=Decimal('2.50')))
            return original(queryset, *args, **kwargs)

        with mock.patch.object(QuerySet, 'select_for_update', espia):
            respuesta = self.accion('confirmar_pago')
        self.assertTrue(cambio)
        self.assertIn('cambió', ' '.join(self.mensajes(respuesta)))
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual((self.stock(), self.stock(otro)), (10, 5))
        self.assertEqual(self.venta.comprobantes.get().estado, 'pendiente')

    def test_si_falla_al_guardar_el_producto_se_revierte_todo(self):
        with mock.patch.object(Producto, 'save', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                self.accion('confirmar_pago')
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.venta.comprobantes.get().estado, 'pendiente')
        self.assertEqual(self.stock(), 10)


class RechazarPagoTests(PanelBase):
    def test_rechazar_marca_el_comprobante_y_el_pedido_sigue_pendiente_de_pago(self):
        respuesta = self.accion('rechazar_pago')
        self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
        comprobante = self.venta.comprobantes.get()
        self.assertEqual(comprobante.estado, 'rechazado')
        self.assertEqual(comprobante.revisado_por, self.dueno)
        self.assertIsNotNone(comprobante.revisado_en)
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.stock(), 10)

    def test_tras_rechazar_el_cliente_puede_subir_otro_y_el_dueno_lo_confirma(self):
        self.accion('rechazar_pago')
        self.assertEqual(self.subir(monto='5.75', cliente=Client()).status_code, 302)
        self.assertEqual(self.venta.comprobantes.count(), 2)
        self.accion('confirmar_pago')
        self.assertEqual(self.estado(), 'pagado')
        estados = list(self.venta.comprobantes.order_by('id').values_list('estado', flat=True))
        self.assertEqual(estados, ['rechazado', 'aprobado'])

    def test_rechazar_dos_veces_o_sin_comprobante_en_revision_se_rechaza(self):
        self.accion('rechazar_pago')
        respuesta = self.accion('rechazar_pago')
        self.assertTrue(self.mensajes(respuesta))
        self.assertEqual(self.venta.comprobantes.get().estado, 'rechazado')
        self.assertEqual(self.estado(), 'pendiente_pago')


class EfectivoTests(PanelBase):
    """S14: el dueño acepta el pedido en efectivo y en ese momento se descuenta el stock."""

    def test_aceptar_efectivo_pasa_a_en_preparacion_y_descuenta_el_stock(self):
        efectivo = self.pedido_efectivo()
        self.assertEqual(self.stock(), 10)
        respuesta = self.accion('aceptar_efectivo', efectivo)
        self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
        self.assertEqual(self.estado(efectivo), 'en_preparacion')
        self.assertEqual(self.stock(), 9)
        self.assertEqual(efectivo.comprobantes.count(), 0)

    def test_aceptar_efectivo_sin_stock_no_cambia_nada(self):
        efectivo = self.pedido_efectivo()
        Producto.objects.filter(pk=self.pan.pk).update(stock=0, estado='vendido')
        respuesta = self.accion('aceptar_efectivo', efectivo)
        self.assertEqual(self.estado(efectivo), 'pendiente_pago')
        self.assertEqual(self.stock(), 0)
        self.assertIn('stock', ' '.join(self.mensajes(respuesta)))

    def test_el_efectivo_avanza_hasta_completada_y_cancelar_devuelve_el_stock_una_vez(self):
        efectivo = self.pedido_efectivo()
        self.accion('aceptar_efectivo', efectivo)
        for esperado in ('listo', 'completada'):
            self.accion('avanzar', efectivo)
            self.assertEqual(self.estado(efectivo), esperado)
        self.assertEqual(self.stock(), 9)

        otro = self.pedido_efectivo()
        self.accion('aceptar_efectivo', otro)
        self.assertEqual(self.stock(), 8)
        self.accion('cancelar', otro)
        self.assertEqual((self.estado(otro), self.stock()), ('anulada', 9))
        self.accion('cancelar', otro)
        self.assertEqual(self.stock(), 9)

    def test_un_pedido_en_efectivo_no_se_confirma_como_pago_y_uno_por_transferencia_no_se_acepta_como_efectivo(self):
        efectivo = self.pedido_efectivo()
        self.accion('confirmar_pago', efectivo)
        self.assertEqual(self.estado(efectivo), 'pendiente_pago')
        self.accion('aceptar_efectivo')
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.stock(), 10)


class AvanzarTests(PanelBase):
    def test_cada_avance_valido_pasa_al_siguiente_estado_sin_tocar_el_stock(self):
        self.accion('confirmar_pago')
        for esperado in ('en_preparacion', 'listo', 'completada'):
            respuesta = self.accion('avanzar')
            self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
            self.assertEqual(self.estado(), esperado)
            self.assertEqual(self.stock(), 9)

    def test_los_saltos_y_las_acciones_fuera_de_orden_se_rechazan_sin_cambios(self):
        casos = [  # (estado inicial, acción)
            ('pendiente_pago', 'avanzar'),
            ('pagado', 'confirmar_pago'), ('pagado', 'rechazar_pago'), ('pagado', 'aceptar_efectivo'),
            ('en_preparacion', 'confirmar_pago'), ('en_preparacion', 'aceptar_efectivo'),
            ('listo', 'confirmar_pago'), ('listo', 'rechazar_pago'),
            ('completada', 'avanzar'), ('completada', 'confirmar_pago'), ('completada', 'cancelar'),
            ('anulada', 'avanzar'), ('anulada', 'cancelar'), ('anulada', 'confirmar_pago'),
        ]
        for estado, accion in casos:
            with self.subTest(estado=estado, accion=accion):
                self.poner_estado(estado)
                antes = Venta.objects.get(pk=self.venta.pk).actualizado_en
                respuesta = self.accion(accion)
                self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
                self.assertTrue(self.mensajes(respuesta))
                self.assertEqual(self.estado(), estado)
                self.assertEqual(self.stock(), 10)
                self.assertEqual(self.venta.comprobantes.get().estado, 'pendiente')
                self.assertEqual(Venta.objects.get(pk=self.venta.pk).actualizado_en, antes)

    def test_confirmar_sin_comprobante_en_revision_se_rechaza(self):
        self.venta.comprobantes.all().delete()
        respuesta = self.accion('confirmar_pago')
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.stock(), 10)
        self.assertTrue(self.mensajes(respuesta))

    def test_confirmar_cuando_el_ultimo_comprobante_ya_fue_rechazado_se_rechaza(self):
        self.accion('rechazar_pago')
        respuesta = self.accion('confirmar_pago')
        self.assertEqual(self.estado(), 'pendiente_pago')
        self.assertEqual(self.venta.comprobantes.get().estado, 'rechazado')
        self.assertTrue(self.mensajes(respuesta))

    def test_la_tabla_de_transiciones_es_la_unica_fuente_de_las_reglas(self):
        self.assertEqual(set(ACCIONES_PEDIDO), set(ACCIONES))
        self.assertEqual(
            {(a, e): t.hasta for (a, e), t in TRANSICIONES_PEDIDO.items() if a == 'avanzar'},
            {('avanzar', 'pagado'): 'en_preparacion', ('avanzar', 'en_preparacion'): 'listo',
             ('avanzar', 'listo'): 'completada', ('avanzar', 'en_camino'): 'completada'},  # Tienda T4b
        )
        self.assertEqual(
            sorted(e for (a, e) in TRANSICIONES_PEDIDO if a == 'cancelar'),
            ['en_camino', 'en_preparacion', 'listo', 'pagado', 'pendiente_pago'],
        )
        self.assertEqual(set(ESTADOS_CON_STOCK_RETENIDO),
                         {'pagado', 'en_preparacion', 'listo', 'en_camino', 'completada'})

    def test_las_acciones_que_ofrece_el_panel_salen_de_la_misma_tabla(self):
        comprobante = self.venta.comprobantes.get()
        self.assertEqual(acciones_disponibles(self.venta, comprobante), ['confirmar_pago', 'rechazar_pago', 'cancelar'])
        self.assertEqual(acciones_disponibles(self.venta, None), ['cancelar'])
        efectivo = self.pedido_efectivo()
        self.assertEqual(acciones_disponibles(efectivo, None), ['aceptar_efectivo', 'cancelar'])
        self.venta.estado = 'listo'
        self.assertEqual(acciones_disponibles(self.venta, comprobante), ['avanzar', 'cancelar'])
        self.venta.estado = 'completada'
        self.assertEqual(acciones_disponibles(self.venta, comprobante), [])


class CancelarTests(PanelBase):
    def test_cancelar_antes_de_descontar_stock_no_toca_el_stock(self):
        respuesta = self.accion('cancelar')
        self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
        self.assertEqual(self.estado(), 'anulada')
        self.assertEqual(self.stock(), 10)

    def test_cancelar_despues_de_confirmar_devuelve_el_stock_una_sola_vez(self):
        self.accion('confirmar_pago')
        self.assertEqual(self.stock(), 9)
        self.accion('cancelar')
        self.assertEqual((self.estado(), self.stock()), ('anulada', 10))
        respuesta = self.accion('cancelar')
        self.assertEqual((self.estado(), self.stock()), ('anulada', 10))
        self.assertTrue(self.mensajes(respuesta))

    def test_cancelar_en_cada_estado_con_stock_retenido_lo_devuelve(self):
        for estado in ('pagado', 'en_preparacion', 'listo'):
            with self.subTest(estado=estado):
                Producto.objects.filter(pk=self.pan.pk).update(stock=9)  # stock ya descontado
                self.poner_estado(estado)
                self.accion('cancelar')
                self.assertEqual((self.estado(), self.stock()), ('anulada', 10))

    def test_un_pedido_anulado_no_se_puede_confirmar_ni_avanzar_y_el_stock_no_cambia(self):
        self.accion('cancelar')
        for accion in ('confirmar_pago', 'rechazar_pago', 'avanzar', 'aceptar_efectivo'):
            self.accion(accion)
        self.assertEqual((self.estado(), self.stock()), ('anulada', 10))

    def test_cancelar_bloquea_la_venta_y_los_productos(self):
        self.accion('confirmar_pago')
        bloqueados = self.espiar_bloqueos()
        self.accion('cancelar')
        self.assertIn(Venta, bloqueados)
        self.assertIn(Producto, bloqueados)


class DefensasTests(PanelBase):
    """Correcciones del verificador: doble toque, comprobante equivocado, efectivo a domicilio, stock incoherente."""

    MENSAJE_CAMBIO = 'El pedido ya cambió de estado; revisa el panel.'

    def subir_otro(self, monto='5.75'):
        self.assertEqual(self.subir(monto=monto, cliente=Client()).status_code, 302)
        return self.venta.comprobantes.order_by('-id').first()

    # D1
    def test_un_doble_toque_en_avanzar_solo_avanza_un_paso(self):
        self.accion('confirmar_pago')
        datos = {'estado_actual': 'pagado'}  # los dos toques salen de la misma pantalla
        self.accion('avanzar', datos=datos)
        self.assertEqual(self.estado(), 'en_preparacion')
        respuesta = self.accion('avanzar', datos=datos)
        self.assertEqual(self.estado(), 'en_preparacion')
        self.assertIn(self.MENSAJE_CAMBIO, self.mensajes(respuesta))

    def test_sin_estado_actual_la_accion_se_rechaza_sin_cambios(self):
        for accion in ACCIONES:
            with self.subTest(accion=accion):
                respuesta = self.accion(accion, datos={})
                self.assertIn(self.MENSAJE_CAMBIO, self.mensajes(respuesta))
        self.assertSinCambios()

    def test_el_formulario_del_panel_envia_estado_actual_y_comprobante(self):
        respuesta = self.client.get(self.url_panel)
        self.assertContains(respuesta, 'name="estado_actual" value="pendiente_pago"')
        self.assertContains(respuesta, f'name="comprobante_id" value="{self.venta.comprobantes.get().pk}"')

    # D2
    def test_confirmar_con_el_comprobante_viejo_despues_de_que_llego_otro_no_aprueba_nada(self):
        viejo = self.venta.comprobantes.get()
        nuevo = self.subir_otro()
        self.assertNotEqual(viejo.pk, nuevo.pk)
        for accion in ('confirmar_pago', 'rechazar_pago'):
            with self.subTest(accion=accion):
                respuesta = self.accion(accion, datos={'estado_actual': 'pendiente_pago', 'comprobante_id': viejo.pk})
                self.assertTrue(self.mensajes(respuesta))
                self.assertEqual(self.estado(), 'pendiente_pago')
                self.assertEqual(self.stock(), 10)
                self.assertEqual(
                    sorted(self.venta.comprobantes.values_list('estado', flat=True)), ['pendiente', 'pendiente'])
                self.assertEqual(self.venta.comprobantes.filter(revisado_por__isnull=False).count(), 0)

    def test_confirmar_o_rechazar_sin_comprobante_id_valido_se_rechaza(self):
        for accion in ('confirmar_pago', 'rechazar_pago'):
            for id_comprobante in (None, 'abc'):
                with self.subTest(accion=accion, id_comprobante=id_comprobante):
                    datos = {'estado_actual': 'pendiente_pago'}
                    if id_comprobante:
                        datos['comprobante_id'] = id_comprobante
                    respuesta = self.accion(accion, datos=datos)
                    self.assertTrue(self.mensajes(respuesta))
                    self.assertSinCambios()

    def test_confirmar_aprueba_el_ultimo_y_rechaza_los_otros_pendientes(self):
        viejo = self.venta.comprobantes.get()
        nuevo = self.subir_otro()
        self.accion('confirmar_pago')
        viejo.refresh_from_db()
        nuevo.refresh_from_db()
        self.assertEqual((nuevo.estado, viejo.estado), ('aprobado', 'rechazado'))
        for comprobante in (viejo, nuevo):
            self.assertEqual(comprobante.revisado_por, self.dueno)
            self.assertIsNotNone(comprobante.revisado_en)
        self.assertEqual(self.estado(), 'pagado')

    def test_rechazar_rechaza_tambien_los_otros_pendientes_y_no_deja_nada_en_revision(self):
        self.subir_otro()
        self.accion('rechazar_pago')
        self.assertEqual(sorted(self.venta.comprobantes.values_list('estado', flat=True)), ['rechazado', 'rechazado'])
        self.assertEqual(self.venta.comprobantes.filter(revisado_por=self.dueno).count(), 2)
        self.assertEqual(self.estado(), 'pendiente_pago')

    # D3
    def test_un_pedido_en_efectivo_con_domicilio_no_se_acepta(self):
        efectivo = self.pedido_efectivo()
        Venta.objects.filter(pk=efectivo.pk).update(tipo_entrega='domicilio')  # lo permite editar_venta
        efectivo.refresh_from_db()
        self.assertNotIn('aceptar_efectivo', acciones_disponibles(efectivo, None))
        respuesta = self.accion('aceptar_efectivo', efectivo)
        self.assertEqual(self.estado(efectivo), 'pendiente_pago')
        self.assertEqual(self.stock(), 10)
        self.assertIn('retiro', ' '.join(self.mensajes(respuesta)))

    # D6
    def test_un_producto_vendido_con_stock_queda_disponible_tras_descontar(self):
        Producto.objects.filter(pk=self.pan.pk).update(stock=3, estado='vendido', vendido_a='Alguien')
        self.accion('confirmar_pago')
        pan = Producto.objects.get(pk=self.pan.pk)
        self.assertEqual((pan.stock, pan.estado, pan.vendido_a), (2, 'disponible', ''))
        self.assertIsNone(Producto.error_estado_stock(pan.estado, pan.stock))

    def test_un_producto_reservado_conserva_su_estado_al_descontar(self):
        Producto.objects.filter(pk=self.pan.pk).update(estado='reservado')
        self.accion('confirmar_pago')
        pan = Producto.objects.get(pk=self.pan.pk)
        self.assertEqual((pan.stock, pan.estado), (9, 'reservado'))
        self.assertIsNone(Producto.error_estado_stock(pan.estado, pan.stock))


class EstadoSoloPorElPanelTests(PanelBase):
    """D5: el estado de una venta no se edita a mano (admin ni editor genérico), porque el stock se deriva de él."""

    def _superadmin(self):
        root = User.objects.create_superuser('root_t5', 'root@example.com', CLAVE)
        cliente = Client()
        cliente.force_login(root)
        return cliente

    def test_el_admin_de_venta_muestra_el_estado_solo_de_lectura(self):
        self.assertIn('estado', admin.site._registry[Venta].readonly_fields)

    def test_el_editor_generico_no_edita_ventas_ni_su_estado(self):
        # Lote 3c (S5): las facturas son de solo lectura en el CRUD genérico (antes se editaban sin el estado).
        cliente = self._superadmin()
        url = reverse('saas_editar_registro', args=['ventas', 'venta', self.venta.pk])
        lista = reverse('saas_listar_registros', args=['ventas', 'venta'])
        respuesta = cliente.get(url)
        self.assertRedirects(respuesta, lista, fetch_redirect_response=False)
        notas_antes = Venta.objects.get(pk=self.venta.pk).notas
        respuesta = cliente.post(url, {'estado': 'listo', 'notas': 'cambio de prueba'}, follow=True)
        self.assertIn('Las facturas no se editan ni se borran desde aquí',
                      ' '.join(str(m) for m in respuesta.context['messages']))
        self.assertEqual(Venta.objects.get(pk=self.venta.pk).notas, notas_antes)
        self.assertEqual(self.estado(), 'pendiente_pago')

    def test_otro_modelo_sigue_editandose_con_todos_sus_campos(self):
        cliente = self._superadmin()
        respuesta = cliente.get(reverse('saas_editar_registro', args=['productos', 'producto', self.pan.pk]))
        self.assertEqual(respuesta.status_code, 200)
        esperados = set(modelform_factory(Producto, exclude=[]).base_fields)
        self.assertEqual(set(respuesta.context['form'].fields), esperados)
        self.assertIn('estado', respuesta.context['form'].fields)


class MatrizDeTransicionesTests(PanelBase):
    """Matriz completa estado × acción × método de pago contra una especificación escrita aparte de la tabla."""

    ESTADOS = ('pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'en_camino', 'completada', 'anulada')
    RETIENEN = ('pagado', 'en_preparacion', 'listo', 'en_camino', 'completada')
    VALIDAS = {
        ('pendiente_pago', 'confirmar_pago', 'transferencia'): 'pagado',
        ('pendiente_pago', 'rechazar_pago', 'transferencia'): 'pendiente_pago',
        ('pendiente_pago', 'aceptar_efectivo', 'efectivo'): 'en_preparacion',
    }
    for _metodo in ('transferencia', 'efectivo'):
        VALIDAS[('pagado', 'avanzar', _metodo)] = 'en_preparacion'
        VALIDAS[('en_preparacion', 'avanzar', _metodo)] = 'listo'
        VALIDAS[('listo', 'avanzar', _metodo)] = 'completada'
        VALIDAS[('en_camino', 'avanzar', _metodo)] = 'completada'  # Tienda T4b
        for _estado in ('pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'en_camino'):
            VALIDAS[(_estado, 'cancelar', _metodo)] = 'anulada'

    def preparar(self, estado, metodo):
        retenido = 1 if estado in self.RETIENEN else 0
        Venta.objects.filter(pk=self.venta.pk).update(estado=estado, metodo_pago=metodo)
        Producto.objects.filter(pk=self.pan.pk).update(stock=10 - retenido, estado='disponible', vendido_a='')
        self.venta.comprobantes.update(estado='pendiente', revisado_por=None, revisado_en=None)

    def test_cada_combinacion_hace_exactamente_lo_que_dice_la_especificacion(self):
        for estado in self.ESTADOS:
            for accion in ACCIONES:
                for metodo in ('transferencia', 'efectivo'):
                    with self.subTest(estado=estado, accion=accion, metodo=metodo):
                        self.preparar(estado, metodo)
                        self.accion(accion)
                        validas = dict(self.VALIDAS)
                        if self.venta.tipo_entrega == 'domicilio':  # Tienda T4b: despachar solo a domicilio
                            validas[('listo', 'despachar', metodo)] = 'en_camino'
                        esperado = validas.get((estado, accion, metodo), estado)
                        self.assertEqual(self.estado(), esperado)
                        retenido = 1 if esperado in self.RETIENEN else 0
                        self.assertEqual(self.stock(), 10 - retenido)

    def test_una_caminata_al_azar_nunca_rompe_el_stock_ni_el_estado_del_producto(self):
        azar = random.Random(20261128)
        resubidas = 0
        for _ in range(6):
            self.preparar('pendiente_pago', 'transferencia')
            for _ in range(25):
                self.accion(azar.choice(ACCIONES))
                estado = self.estado()
                retenido = 1 if estado in self.RETIENEN else 0
                pan = Producto.objects.get(pk=self.pan.pk)
                self.assertEqual(pan.stock, 10 - retenido, estado)
                self.assertIsNone(Producto.error_estado_stock(pan.estado, pan.stock))
                ultimo = ultimo_comprobante(self.venta)
                if ultimo.estado == 'rechazado' and estado == 'pendiente_pago':  # el cliente sube otro
                    ComprobantePago.objects.create(
                        venta=self.venta, imagen=ultimo.imagen.name, monto_declarado=Decimal('5.75'))
                    resubidas += 1
        self.assertGreater(resubidas, 0)


class MetodoYSeguridadTests(PanelBase):
    def test_get_en_cualquier_accion_se_rechaza_y_no_cambia_nada(self):
        for accion in ACCIONES:
            with self.subTest(accion=accion):
                self.assertEqual(self.client.get(self.url_accion(accion)).status_code, 405)
        self.assertSinCambios()

    def test_una_accion_desconocida_responde_404(self):
        self.assertEqual(self.client.post(self.url_accion('regalar')).status_code, 404)
        self.assertSinCambios()

    def test_sin_token_csrf_las_acciones_se_rechazan(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.dueno)
        for accion in ACCIONES:
            with self.subTest(accion=accion):
                self.assertEqual(cliente.post(self.url_accion(accion)).status_code, 403)
        self.assertSinCambios()

    def test_el_panel_incluye_el_token_csrf_en_cada_formulario(self):
        respuesta = self.client.get(self.url_panel)
        self.assertContains(respuesta, 'csrfmiddlewaretoken')

    def test_un_anonimo_es_enviado_al_login_y_no_cambia_nada(self):
        anonimo = Client()
        self.assertEqual(anonimo.get(self.url_panel).status_code, 302)
        for accion in ACCIONES:
            respuesta = anonimo.post(self.url_accion(accion))
            self.assertEqual(respuesta.status_code, 302)
            self.assertIn('login', respuesta.url)
        self.assertSinCambios()

    def test_un_empleado_con_permiso_de_editar_puede_actuar(self):
        cliente = self.empleado({'ventas': ['ver', 'editar']})
        self.assertEqual(cliente.get(self.url_panel).status_code, 200)
        self.accion('confirmar_pago', cliente=cliente)
        self.assertEqual(self.estado(), 'pagado')

    def test_un_empleado_solo_con_ver_ve_el_panel_pero_no_puede_actuar(self):
        cliente = self.empleado({'ventas': ['ver']})
        self.assertEqual(cliente.get(self.url_panel).status_code, 200)
        for accion in ACCIONES:
            self.assertEqual(self.accion(accion, cliente=cliente).status_code, 403)
        self.assertSinCambios()

    def test_un_empleado_sin_el_modulo_ventas_no_entra(self):
        cliente = self.empleado({'tienda': ['ver', 'editar']}, modulo='tienda')
        self.assertEqual(cliente.get(self.url_panel).status_code, 403)
        for accion in ACCIONES:
            self.assertEqual(self.accion(accion, cliente=cliente).status_code, 403)
        self.assertSinCambios()


class AislamientoTests(PanelBase):
    """S9: otra empresa recibe 404 en cada acción y no cambia nada."""

    def test_el_dueno_de_otra_empresa_recibe_404_en_cada_accion_y_nada_cambia(self):
        otra, dueno_otra = crear_empresa_con_dueno('intrusa')
        intruso = Client()
        intruso.force_login(dueno_otra)
        for accion in ACCIONES:
            with self.subTest(accion=accion):
                self.assertEqual(self.accion(accion, cliente=intruso).status_code, 404)
        self.assertSinCambios()
        self.assertIsNone(self.venta.comprobantes.get().revisado_por)

    def test_mi_dueno_recibe_404_con_el_pedido_de_otra_empresa_y_no_cambia_nada(self):
        otra, venta_ajena, producto = self.pedido_de_otra_empresa()
        for accion in ACCIONES:
            with self.subTest(accion=accion):
                self.assertEqual(self.accion(accion, venta=venta_ajena).status_code, 404)
        self.assertEqual(self.estado(venta_ajena), 'pendiente_pago')
        self.assertEqual(venta_ajena.comprobantes.get().estado, 'pendiente')
        self.assertEqual(Producto.objects.get(pk=producto.pk).stock, 4)

    def test_una_venta_de_mostrador_responde_404_en_cada_accion(self):
        mostrador = Venta.objects.create(empresa=self.empresa, cliente=self.venta.cliente)
        for accion in ACCIONES:
            with self.subTest(accion=accion):
                self.assertEqual(self.accion(accion, venta=mostrador).status_code, 404)
        self.assertEqual(self.estado(mostrador), 'completada')

    def test_un_superadmin_va_a_su_panel_saas_y_no_cambia_nada(self):
        # Antes recibía 404 (el decorador lo dejaba pasar y la vista no hallaba la venta).
        root = User.objects.create_superuser('root', 'root@example.com', CLAVE)
        cliente = Client()
        cliente.force_login(root)
        for accion in ACCIONES:
            self.assertRedirects(
                self.accion(accion, cliente=cliente), reverse('dashboard_saas'), fetch_redirect_response=False)
        self.assertSinCambios()


class AceptacionTests(PanelBase):
    """S8: dado un pedido de $5,00, el cliente sube su comprobante, el dueño lo ve con la imagen y con un toque pasa a pagado."""

    def test_el_cliente_sube_su_comprobante_el_dueno_lo_ve_con_la_imagen_y_con_un_toque_pasa_a_pagado(self):
        cliente = Client()
        resp = cliente.post(self.url, self.datos(), REMOTE_ADDR='203.0.113.77')
        self.assertEqual(resp.status_code, 201)
        pedido = Venta.objects.latest('id')
        self.assertEqual(pedido.subtotal, Decimal('5.00'))
        self.assertEqual(pedido.total, Decimal('5.75'))  # el IVA va al final (S2)

        subida = cliente.post(self.url_subida(pedido), {'monto_declarado': '5.75', 'imagen': archivo()},
                              REMOTE_ADDR='203.0.113.77')
        self.assertEqual(subida.status_code, 302)
        self.assertEqual(self.estado(pedido), 'pendiente_pago')
        # La página pública nunca muestra la imagen.
        comprobante = pedido.comprobantes.get()
        self.assertNotContains(cliente.get(self.url_pagina(pedido)), comprobante.imagen.url)

        panel = self.client.get(self.url_panel)
        self.assertContains(panel, pedido.numero_factura)
        self.assertContains(panel, comprobante.imagen.url)
        self.assertContains(panel, '5.75')

        self.accion('confirmar_pago', pedido)
        self.assertEqual(self.estado(pedido), 'pagado')
        self.assertEqual(pedido.comprobantes.get().estado, 'aprobado')


class PreservacionTests(PanelBase):
    def test_la_venta_de_mostrador_sigue_descontando_stock_y_marcando_vendido(self):
        self.pan.stock = 1
        self.pan.save(update_fields=['stock'])
        datos = {
            'cliente_id': '', 'nombre_cliente': 'Luis', 'productos': [str(self.pan.id)],
            'descuento': '0', 'envio': '0', 'otros_gastos': '0', 'descripcion_otros': '', 'notas': '',
            'metodo_pago': 'efectivo', 'ruc_cliente': '',
        }
        self.client.post(reverse('crear_venta'), datos)
        venta = Venta.objects.get(canal='mostrador')
        self.assertEqual((venta.estado, venta.canal), ('completada', 'mostrador'))
        pan = Producto.objects.get(pk=self.pan.pk)
        self.assertEqual((pan.stock, pan.estado, pan.vendido_a), (0, 'vendido', 'Luis'))

    def test_la_pagina_publica_del_pedido_sigue_funcionando(self):
        anonimo = Client()
        respuesta = anonimo.get(self.url_pagina())
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, self.venta.numero_factura)

    def test_crear_un_pedido_sigue_sin_descontar_stock(self):
        self.crear_pedido()
        self.assertEqual(self.stock(), 10)

    def test_la_lista_de_ventas_sigue_mostrando_el_pedido(self):
        self.assertEqual(self.client.get(reverse('lista_ventas')).status_code, 200)


class EnCaminoTests(PanelBase):
    """Tienda T4b (S5): «en camino» para pedidos a domicilio; el stock sigue descontado; se entrega o se cancela."""

    def a_domicilio_listo(self):
        Venta.objects.filter(pk=self.venta.pk).update(
            tipo_entrega='domicilio', direccion_entrega='Av. 1 y Calle 2', metodo_pago='transferencia', estado='listo')
        Producto.objects.filter(pk=self.pan.pk).update(stock=9)

    def test_un_pedido_a_domicilio_listo_pasa_a_en_camino_y_luego_a_entregado(self):
        self.a_domicilio_listo()
        self.accion('despachar')
        self.assertEqual((self.estado(), self.stock()), ('en_camino', 9))
        self.accion('avanzar')
        self.assertEqual((self.estado(), self.stock()), ('completada', 9))

    def test_cancelar_en_camino_devuelve_el_stock(self):
        self.a_domicilio_listo()
        self.accion('despachar')
        self.accion('cancelar')
        self.assertEqual((self.estado(), self.stock()), ('anulada', 10))

    def test_un_pedido_para_retirar_no_se_despacha(self):
        Venta.objects.filter(pk=self.venta.pk).update(tipo_entrega='retiro', estado='listo')
        self.accion('despachar')
        self.assertEqual(self.estado(), 'listo')

    def test_el_cliente_ve_nombres_claros_del_estado(self):
        from .pedidos import estado_para_cliente
        casos = {('pendiente_pago', 'retiro'): 'Recibido', ('pagado', 'retiro'): 'Confirmado',
                 ('en_preparacion', 'retiro'): 'Preparando', ('listo', 'retiro'): 'Listo para retirar',
                 ('listo', 'domicilio'): 'Listo para enviar', ('en_camino', 'domicilio'): 'En camino',
                 ('completada', 'retiro'): 'Entregado', ('anulada', 'domicilio'): 'Cancelado'}
        for (estado, entrega), texto in casos.items():
            with self.subTest(estado=estado, entrega=entrega):
                self.assertEqual(estado_para_cliente(Venta(estado=estado, tipo_entrega=entrega)), texto)
        respuesta = self.client.get(reverse('pedido_publico', args=[self.venta.empresa.slug, self.venta.token]))
        self.assertContains(respuesta, estado_para_cliente(self.venta))
