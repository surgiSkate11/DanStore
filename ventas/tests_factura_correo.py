"""Tienda T5 (S7, S8): factura por correo al confirmar, reenviar, y consumidor final según el SRI."""
from decimal import Decimal
from unittest import mock

from django.contrib.messages import get_messages
from django.core import mail
from django.urls import reverse

from empresas.models import AjustesTienda

from .models import ConfiguracionFactura, Venta
from .pedidos import aplicar_accion_pedido
from .tests_checkout_tienda import Base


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
        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertEqual(correo.to, ['ana@example.com'])
        self.assertIn(venta.numero_factura, correo.subject)
        self.assertIn(self.empresa.nombre, correo.subject)
        html = correo.alternatives[0][0]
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
        self.assertEqual(len(mail.outbox), 1)

    def test_si_falla_el_correo_el_pedido_queda_confirmado_y_sin_marca_de_envio(self):
        venta = self.pedido_en_efectivo()
        with mock.patch('django.core.mail.EmailMultiAlternatives.send', side_effect=OSError('smtp caído')):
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
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('Factura reenviada a ana@example.com.', [str(m) for m in get_messages(respuesta.wsgi_request)])

    def test_otra_empresa_no_puede_reenviar_la_factura(self):
        venta = self.pedido_en_efectivo()
        from empresas.testing import crear_empresa_con_dueno
        _, intruso = crear_empresa_con_dueno('intrusa')
        self.client.force_login(intruso)
        self.assertEqual(self.client.post(reverse('reenviar_factura', args=[venta.pk])).status_code, 404)
        self.assertEqual(len(mail.outbox), 0)


class SinCorreoTests(Base):
    def test_sin_correo_no_se_envia_y_el_negocio_lo_ve_al_reenviar(self):
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': False})
        self.pedir(metodo_pago='efectivo')
        venta = Venta.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            aplicar_accion_pedido(self.empresa, venta.pk, 'aceptar_efectivo', self.dueno,
                                  estado_actual='pendiente_pago')
        self.assertEqual(len(mail.outbox), 0)
        self.client.force_login(self.dueno)
        respuesta = self.client.post(reverse('reenviar_factura', args=[venta.pk]))
        self.assertIn('Esta venta no tiene correo del cliente: descarga la factura e imprímela o envíala tú.',
                      [str(m) for m in get_messages(respuesta.wsgi_request)])
        self.assertEqual(len(mail.outbox), 0)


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
        self.assertEqual(len(mail.outbox), 0)
        self.client.force_login(self.dueno)
        respuesta = self.client.post(reverse('reenviar_factura', args=[venta.pk]))
        self.assertNotIn('secreto@otra.com', ' '.join(str(m) for m in get_messages(respuesta.wsgi_request)))
        self.assertEqual(len(mail.outbox), 0)
        venta.refresh_from_db()
        self.assertEqual(venta.factura_enviada_a, '')
