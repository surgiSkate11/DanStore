"""Tienda T5 (S7, S8): factura por correo al confirmar, reenviar, y consumidor final según el SRI."""
from decimal import Decimal
from unittest import mock

from django.contrib.messages import get_messages
from django.urls import reverse

from empresas.models import AjustesTienda

from .models import ConfiguracionFactura, Venta
from .pedidos import aplicar_accion_pedido
from .tests_checkout_tienda import Base as BaseCheckout


class Base(BaseCheckout):
    """El correo sale por `enviar_correo_saas` (SMTP real): en las pruebas se reemplaza y se registra cada envío."""

    def setUp(self):
        super().setUp()
        self.enviados = []

        def falso(asunto, cuerpo, destinatarios, html_message=None, **_):
            if getattr(self, 'falla_correo', None):
                raise self.falla_correo
            self.enviados.append({'asunto': asunto, 'to': list(destinatarios), 'html': html_message})
            return 1

        parche = mock.patch('ventas.factura_correo.enviar_correo_saas', side_effect=falso)
        parche.start()
        self.addCleanup(parche.stop)


class FacturaPorCorreoTests(Base):
    def setUp(self):
        super().setUp()
        self.ingresar()

    def pedido_en_efectivo(self):
        respuesta = self.pedir(metodo_pago='efectivo')
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:200])
        return Venta.objects.get()

    def confirmar(self, venta):
        with self.captureOnCommitCallbacks(execute=True):
            aplicar_accion_pedido(self.empresa, venta.pk, 'aceptar_efectivo', self.dueno,
                                  estado_actual='pendiente_pago')

    def test_al_confirmar_se_envia_la_factura_al_correo_de_la_cuenta(self):
        venta = self.pedido_en_efectivo()
        self.confirmar(venta)
        self.assertEqual(len(self.enviados), 1)
        correo = self.enviados[0]
        self.assertEqual(correo['to'], ['ana@example.com'])
        self.assertIn(venta.numero_factura, correo['asunto'])
        self.assertIn(self.empresa.nombre, correo['asunto'])
        html = correo['html']
        self.assertIn(venta.numero_factura, html)
        venta.refresh_from_db()
        self.assertEqual(venta.factura_enviada_a, 'ana@example.com')
        self.assertIsNotNone(venta.factura_enviada_en)

    def test_confirmar_dos_veces_no_envia_dos_correos(self):
        venta = self.pedido_en_efectivo()
        self.confirmar(venta)
        try:
            self.confirmar(venta)  # ya no está pendiente: la acción no hace nada o se rechaza
        except Exception:  # noqa: BLE001 - lo que importa es que no salga otro correo
            pass
        self.assertEqual(len(self.enviados), 1)

    def test_si_falla_el_correo_el_pedido_queda_confirmado_y_sin_marca_de_envio(self):
        venta = self.pedido_en_efectivo()
        self.falla_correo = OSError('smtp caído')
        self.confirmar(venta)
        venta.refresh_from_db()
        self.assertEqual(venta.estado, 'en_preparacion')
        self.assertIsNone(venta.factura_enviada_en)

    def test_reenviar_la_factura_desde_el_panel(self):
        venta = self.pedido_en_efectivo()
        self.confirmar(venta)
        self.client.force_login(self.dueno)
        respuesta = self.client.post(reverse('reenviar_factura', args=[venta.pk]))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(len(self.enviados), 2)
        self.assertIn('Factura reenviada a ana@example.com.', [str(m) for m in get_messages(respuesta.wsgi_request)])

    def test_otra_empresa_no_puede_reenviar_la_factura(self):
        venta = self.pedido_en_efectivo()
        from empresas.testing import crear_empresa_con_dueno
        _, intruso = crear_empresa_con_dueno('intrusa')
        self.client.force_login(intruso)
        self.assertEqual(self.client.post(reverse('reenviar_factura', args=[venta.pk])).status_code, 404)
        self.assertEqual(len(self.enviados), 0)


class SinCorreoTests(Base):
    def test_sin_correo_no_se_envia_y_el_negocio_lo_ve_al_reenviar(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': False})
        self.pedir(metodo_pago='efectivo')
        venta = Venta.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            aplicar_accion_pedido(self.empresa, venta.pk, 'aceptar_efectivo', self.dueno,
                                  estado_actual='pendiente_pago')
        self.assertEqual(len(self.enviados), 0)
        self.client.force_login(self.dueno)
        respuesta = self.client.post(reverse('reenviar_factura', args=[venta.pk]))
        self.assertIn('Esta venta no tiene correo del cliente: descarga la factura e imprímela o envíala tú.',
                      [str(m) for m in get_messages(respuesta.wsgi_request)])
        self.assertEqual(len(self.enviados), 0)


class ConsumidorFinalTests(Base):
    def setUp(self):
        super().setUp()
        self.ingresar()
        self.pan.precio = Decimal('30.00')
        self.pan.save(update_fields=['precio'])

    def test_el_consumidor_final_por_defecto_tiene_13_nueves(self):
        config = ConfiguracionFactura.obtener_configuracion(self.otra.id)
        self.assertEqual(config.id_consumidor_final, '9999999999999')

    def test_un_pedido_de_mas_de_50_sin_cedula_se_rechaza(self):
        respuesta = self.pedir()  # 2 x $30 = $60 + IVA
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(respuesta.json()['errores']['cedula'],
                         ['Para compras de más de $50 se necesita la cédula o el RUC del cliente.'])
        self.assertFalse(Venta.objects.exists())

    def test_con_cedula_si_se_crea(self):
        self.assertEqual(self.pedir(cedula='0102030405').status_code, 201)

    def test_hasta_50_como_consumidor_final_si_se_crea(self):
        self.pan.precio = Decimal('10.00')
        self.pan.save(update_fields=['precio'])
        self.assertEqual(self.pedir().status_code, 201)


class CorreoDeOtraEmpresaTests(Base):
    """GGA: el correo de un Cliente compartido (lo cargó otra empresa) nunca recibe ni muestra facturas ajenas."""

    def test_pedido_con_la_cedula_de_un_cliente_de_otra_empresa_no_usa_su_correo(self):
        from clientes.models import Cliente
        ajeno = Cliente.objects.create(nombre='Cliente de B', ruc_cedula='0102030405', email='secreto@otra.com')
        ajeno.empresas.add(self.otra)
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': False})
        self.assertEqual(self.pedir(metodo_pago='efectivo', cedula='0102030405').status_code, 201)
        venta = Venta.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            aplicar_accion_pedido(self.empresa, venta.pk, 'aceptar_efectivo', self.dueno,
                                  estado_actual='pendiente_pago')
        self.assertEqual(len(self.enviados), 0)
        self.client.force_login(self.dueno)
        respuesta = self.client.post(reverse('reenviar_factura', args=[venta.pk]))
        self.assertNotIn('secreto@otra.com', ' '.join(str(m) for m in get_messages(respuesta.wsgi_request)))
        self.assertEqual(len(self.enviados), 0)
        venta.refresh_from_db()
        self.assertEqual(venta.factura_enviada_a, '')


class ReenvioSoloDeVentasConfirmadasTests(Base):
    """GGA: no se manda la factura de un pedido sin confirmar ni de una venta anulada, aunque llegue un POST directo."""

    def test_pedido_pendiente_no_se_envia(self):
        self.ingresar()
        self.pedir(metodo_pago='efectivo')
        venta = Venta.objects.get()
        self.client.force_login(self.dueno)
        respuesta = self.client.post(reverse('reenviar_factura', args=[venta.pk]))
        self.assertIn('Esta venta todavía no está confirmada o fue anulada: no tiene factura para enviar.',
                      [str(m) for m in get_messages(respuesta.wsgi_request)])
        self.assertEqual(len(self.enviados), 0)

    def test_el_detalle_de_un_consumidor_final_no_enlaza_a_su_ficha(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': False})
        self.pedir()
        venta = Venta.objects.get()
        self.client.force_login(self.dueno)
        detalle = self.client.get(reverse('detalle_venta', args=[venta.pk])).content.decode()
        self.assertNotIn(reverse('detalle_cliente', args=[venta.cliente_id]), detalle)


class FalloAlArmarElCorreoTests(Base):
    def test_si_falla_la_plantilla_la_confirmacion_no_da_error(self):
        self.ingresar()
        self.pedir(metodo_pago='efectivo')
        venta = Venta.objects.get()
        with mock.patch('ventas.factura_correo.render_to_string', side_effect=RuntimeError('plantilla rota')):
            with self.captureOnCommitCallbacks(execute=True):
                aplicar_accion_pedido(self.empresa, venta.pk, 'aceptar_efectivo', self.dueno,
                                      estado_actual='pendiente_pago')
        venta.refresh_from_db()
        self.assertEqual((venta.estado, venta.factura_enviada_en), ('en_preparacion', None))
