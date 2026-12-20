"""Lote 3c: facturación robusta (sin datos a medias), anulación, inmutabilidad y auditoría (S1-S5)."""
import uuid
from decimal import Decimal
from unittest import mock

from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto

from .models import DetalleVenta, RegistroAuditoria, Venta


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('robusta')
        tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        self.producto = Producto.objects.create(
            empresa=self.empresa, nombre='Baguette', tipo_producto=tipo,
            precio=Decimal('2.00'), stock=5, estado='disponible')
        self.cliente = Cliente.objects.create(nombre='Lucia', ruc_cedula='1111111111')
        self.cliente.empresas.add(self.empresa)
        self.client.force_login(self.dueno)

    def datos(self, **extra):
        datos = {'descuento': '0', 'envio': '0', 'otros_gastos': '0', 'descripcion_otros': '', 'notas': '',
                 'metodo_pago': 'efectivo', 'ruc_cliente': '', 'cliente_id': str(self.cliente.pk),
                 'productos': [str(self.producto.pk), str(self.producto.pk)], 'token_envio': str(uuid.uuid4())}
        datos.update(extra)
        return datos

    def vender(self, **extra):
        self.client.post(reverse('crear_venta'), self.datos(**extra))
        return Venta.objects.latest('id')

    def stock(self):
        return Producto.objects.get(pk=self.producto.pk).stock

    def mensajes(self, respuesta):
        return ' '.join(str(m) for m in get_messages(respuesta.wsgi_request))


class SinDatosAMediasTests(Base):
    """S1: si algo falla a mitad de camino no queda nada guardado."""

    def test_falla_al_guardar_un_detalle_no_deja_venta_ni_stock_ni_auditoria(self):
        with mock.patch.object(DetalleVenta, 'save', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse('crear_venta'), self.datos())
        self.assertFalse(Venta.objects.exists())
        self.assertFalse(DetalleVenta.objects.exists())
        self.assertEqual(self.stock(), 5)
        self.assertFalse(RegistroAuditoria.objects.exists())

    def test_falla_al_devolver_el_stock_no_anula_la_venta(self):
        venta = self.vender()
        with mock.patch('ventas.views._devolver_stock', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse('anular_venta', args=[venta.pk]))
        venta.refresh_from_db()
        self.assertEqual(venta.estado, 'completada')
        self.assertEqual(self.stock(), 3)
        self.assertFalse(RegistroAuditoria.objects.filter(accion='venta_anulada').exists())


class AuditoriaTests(Base):
    """S4: cada operación crítica deja una fila con empresa, usuario y datos."""

    def test_crear_venta_deja_un_registro(self):
        venta = self.vender()
        registro = RegistroAuditoria.objects.get(accion='venta_creada')
        self.assertEqual((registro.empresa, registro.usuario, registro.objeto_id),
                         (self.empresa, self.dueno, venta.pk))
        self.assertEqual(registro.datos['unidades'], 2)

    def test_editar_venta_registra_antes_y_despues(self):
        venta = self.vender()
        self.client.post(reverse('editar_venta', args=[venta.pk]), self.datos(descuento='1.00'))
        registro = RegistroAuditoria.objects.get(accion='venta_editada')
        self.assertEqual(registro.datos['antes']['descuento'], '0.00')
        self.assertEqual(registro.datos['despues']['descuento'], '1.00')

    def test_el_admin_de_auditoria_es_de_solo_lectura_y_solo_superusuario(self):
        modelo_admin = admin.site._registry[RegistroAuditoria]
        request = RequestFactory().get('/')
        request.user = self.dueno
        self.assertFalse(modelo_admin.has_module_permission(request))
        request.user = User.objects.create_superuser('raiz_l3c', 'r@example.com', 'Clave-prueba-123')
        self.assertTrue(modelo_admin.has_view_permission(request))
        self.assertFalse(modelo_admin.has_change_permission(request))
        self.assertFalse(modelo_admin.has_delete_permission(request))


class EditarVentaTests(Base):
    """S2: solo se edita lo que todavía se puede corregir, con datos válidos."""

    def test_metodo_de_pago_invalido_se_rechaza_sin_cambios(self):
        venta = self.vender()
        respuesta = self.client.post(reverse('editar_venta', args=[venta.pk]), self.datos(metodo_pago='bitcoin'))
        self.assertIn('método de pago válido', self.mensajes(respuesta))
        venta.refresh_from_db()
        self.assertEqual(venta.metodo_pago, 'efectivo')

    def test_una_venta_anulada_no_se_edita(self):
        venta = self.vender()
        self.client.post(reverse('anular_venta', args=[venta.pk]))
        total = Venta.objects.get(pk=venta.pk).total
        respuesta = self.client.post(reverse('editar_venta', args=[venta.pk]), self.datos(descuento='1.00'))
        self.assertIn('ya no se puede editar', self.mensajes(respuesta))
        self.assertEqual(Venta.objects.get(pk=venta.pk).total, total)

    def test_un_pedido_cobrado_no_se_edita(self):
        venta = self.vender()
        Venta.objects.filter(pk=venta.pk).update(canal='tienda', estado='pagado')
        respuesta = self.client.post(reverse('editar_venta', args=[venta.pk]), self.datos(descuento='1.00'))
        self.assertIn('ya no se puede editar', self.mensajes(respuesta))
        self.assertEqual(Venta.objects.get(pk=venta.pk).descuento, Decimal('0'))


class AnularVentaTests(Base):
    """S3: anular devuelve el stock una sola vez y queda registrado."""

    def test_get_muestra_la_confirmacion_sin_anular(self):
        venta = self.vender()
        respuesta = self.client.get(reverse('anular_venta', args=[venta.pk]))
        self.assertContains(respuesta, 'Confirmar anulación')
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'completada')

    def test_anular_devuelve_el_stock_y_audita(self):
        venta = self.vender()
        self.assertEqual(self.stock(), 3)
        self.client.post(reverse('anular_venta', args=[venta.pk]))
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'anulada')
        self.assertEqual(self.stock(), 5)
        self.assertEqual(RegistroAuditoria.objects.get(accion='venta_anulada').datos['unidades_devueltas'], 2)

    def test_anular_dos_veces_no_devuelve_stock_de_nuevo(self):
        venta = self.vender()
        self.client.post(reverse('anular_venta', args=[venta.pk]))
        respuesta = self.client.post(reverse('anular_venta', args=[venta.pk]))
        self.assertIn('ya estaba anulada', self.mensajes(respuesta))
        self.assertEqual(self.stock(), 5)

    def test_un_pedido_de_la_tienda_no_se_anula_por_aqui(self):
        venta = self.vender()
        Venta.objects.filter(pk=venta.pk).update(canal='tienda')
        respuesta = self.client.post(reverse('anular_venta', args=[venta.pk]))
        self.assertIn('Solo se anulan ventas de mostrador', self.mensajes(respuesta))
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'completada')

    def test_una_venta_importada_de_sheets_no_se_anula_ni_toca_el_stock(self):
        venta = self.vender()
        Venta.objects.filter(pk=venta.pk).update(origen='sheets')
        respuesta = self.client.post(reverse('anular_venta', args=[venta.pk]))
        self.assertIn('Solo se anulan ventas de mostrador', self.mensajes(respuesta))
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'completada')
        self.assertEqual(self.stock(), 3)
        self.assertFalse(RegistroAuditoria.objects.filter(accion='venta_anulada').exists())

    def test_otra_empresa_no_puede_anular(self):
        venta = self.vender()
        _, otro = crear_empresa_con_dueno('rival-l3c')
        self.client.force_login(otro)
        self.assertEqual(self.client.post(reverse('anular_venta', args=[venta.pk])).status_code, 404)
        self.assertEqual(Venta.objects.get(pk=venta.pk).estado, 'completada')
        self.assertEqual(self.stock(), 3)


class InmutabilidadTests(Base):
    """S5: una factura emitida conserva sus datos fijos y no se borra."""

    def test_no_cambia_el_numero_ni_el_cliente(self):
        venta = self.vender()
        otro = Cliente.objects.create(nombre='Otro', ruc_cedula='2222222222')
        for campo, valor in (('numero_factura', 'X-1'), ('cliente', otro)):
            with self.subTest(campo=campo):
                copia = Venta.objects.get(pk=venta.pk)
                setattr(copia, campo, valor)
                with self.assertRaises(ValidationError):
                    copia.save()

    def test_una_venta_no_se_borra(self):
        venta = self.vender()
        with self.assertRaises(ValidationError):
            venta.delete()
        with self.assertRaises(ValidationError):
            venta.detalles.first().delete()
        self.assertTrue(Venta.objects.filter(pk=venta.pk).exists())

    def test_crud_generico_no_edita_ni_borra_ventas(self):
        venta = self.vender()
        superadmin = User.objects.create_superuser('raiz_crud_l3c', 'c@example.com', 'Clave-prueba-123')
        self.client.force_login(superadmin)
        aviso = 'Las facturas no se editan ni se borran desde aquí'
        # Ni siquiera se ofrece el formulario de edición: redirige a la lista con el aviso.
        respuesta = self.client.get(reverse('saas_editar_registro', args=['ventas', 'venta', venta.pk]))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(aviso, self.mensajes(respuesta))
        respuesta = self.client.post(reverse('saas_eliminar_registro', args=['ventas', 'venta', venta.pk]))
        self.assertIn(aviso, self.mensajes(respuesta))
        self.assertEqual(Venta.objects.get(pk=venta.pk).total, venta.total)

    def test_el_admin_no_borra_ventas_y_el_detalle_es_de_solo_lectura(self):
        venta = self.vender()
        request = RequestFactory().get('/')
        request.user = User.objects.create_superuser('raiz_admin_l3c', 'a@example.com', 'Clave-prueba-123')
        modelo_admin = admin.site._registry[Venta]
        self.assertFalse(modelo_admin.has_delete_permission(request, venta))
        self.assertIn('numero_factura', modelo_admin.get_readonly_fields(request, venta))
        inline = modelo_admin.get_inline_instances(request, venta)[0]
        self.assertFalse(inline.has_change_permission(request, venta))


# ── Avisos de la verificación independiente (868176d) ────────────────────────────────────────────

from .tests_pedido_publico import PedidoBase  # noqa: E402


class AuditoriaPedidoTiendaTests(PedidoBase):
    def test_crear_un_pedido_en_la_tienda_deja_auditoria_de_esa_empresa(self):
        self.enviar(self.datos())
        venta = Venta.objects.get()
        registro = RegistroAuditoria.objects.get(accion='pedido_creado')
        self.assertEqual((registro.empresa, registro.objeto_id, registro.usuario), (self.empresa, venta.pk, None))


class BorradoMasivoTests(Base):
    def test_borrar_por_queryset_no_borra_ventas_de_mostrador(self):
        venta = self.vender()
        with self.assertRaises(ValidationError):
            Venta.objects.filter(pk=venta.pk).delete()
        with self.assertRaises(ValidationError):
            DetalleVenta.objects.filter(venta=venta).delete()
        self.assertTrue(Venta.objects.filter(pk=venta.pk).exists())
        self.assertEqual(DetalleVenta.objects.filter(venta=venta).count(), 2)

    def test_borrar_por_queryset_si_borra_ventas_de_sheets(self):
        venta = self.vender()
        Venta.objects.filter(pk=venta.pk).update(origen='sheets')
        Venta.objects.filter(pk=venta.pk).delete()
        self.assertFalse(Venta.objects.filter(pk=venta.pk).exists())


class AdminVentaAnuladaTests(Base):
    def test_una_venta_anulada_es_toda_de_solo_lectura_en_el_admin(self):
        venta = self.vender()
        Venta.objects.filter(pk=venta.pk).update(estado='anulada')
        modelo_admin = admin.site._registry[Venta]
        pedido = RequestFactory().get('/')
        pedido.user = User.objects.create_superuser('root', 'r@example.com', 'Clave-prueba-123')
        solo_lectura = set(modelo_admin.get_readonly_fields(pedido, Venta.objects.get(pk=venta.pk)))
        self.assertTrue({'notas', 'descuento', 'metodo_pago'} <= solo_lectura)
        self.assertFalse(modelo_admin.has_change_permission(pedido, Venta.objects.get(pk=venta.pk)))


class CrudGenericoCrearTests(Base):
    def test_el_crud_generico_no_crea_ventas(self):
        root = User.objects.create_superuser('root', 'r@example.com', 'Clave-prueba-123')
        self.client.force_login(root)
        for modelo in ('venta', 'detalleventa', 'comprobantepago'):
            with self.subTest(modelo=modelo):
                antes = Venta.objects.count(), DetalleVenta.objects.count()
                respuesta = self.client.post(reverse('saas_crear_registro', args=['ventas', modelo]), {})
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn('Las facturas no se editan ni se borran desde aquí', self.mensajes(respuesta))
                self.assertEqual((Venta.objects.count(), DetalleVenta.objects.count()), antes)
