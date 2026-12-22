"""Comprobante de deuda: el cliente sale por su id (filtrado por empresa) y la fecha va en hora local."""
from datetime import datetime, timezone as zona_utc
from decimal import Decimal
from unittest import mock

from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto


class ComprobanteDeudaBase(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('deudas')
        self.otra, _ = crear_empresa_con_dueno('deudas-otra')
        self.tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        self.client.force_login(self.dueno)

    def cliente(self, nombre, cedula, telefono='', empresa=None):
        cliente = Cliente.objects.create(nombre=nombre, ruc_cedula=cedula, telefono=telefono)
        cliente.empresas.add(empresa or self.empresa)
        return cliente

    def reservar(self, nombre, producto='Baguette', empresa=None, precio='2.00'):
        empresa = empresa or self.empresa
        tipo = self.tipo if empresa == self.empresa else TipoProducto.objects.create(empresa=empresa, nombre='Otro')
        return Producto.objects.create(
            empresa=empresa, nombre=producto, tipo_producto=tipo, precio=Decimal(precio),
            stock=1, estado='reservado', vendido_a=nombre)

    def pdf(self, cliente_id):
        """Pide el comprobante sin renderizar el PDF real: devuelve (respuesta, HTML que se habría convertido)."""
        with mock.patch('ventas.views.HTML') as html:
            html.return_value.write_pdf.return_value = b'%PDF-prueba'
            resp = self.client.get(reverse('generar_comprobante_deuda_pdf', args=[cliente_id]))
        texto = html.call_args.kwargs.get('string', '') if html.called else ''
        return resp, texto


class ComprobanteDeudaPorIdTests(ComprobanteDeudaBase):
    def test_genera_el_pdf_del_cliente(self):
        cliente = self.cliente('Lucia Panadera', '1710034065', telefono='0991234567')
        self.reservar('Lucia Panadera')
        resp, html = self.pdf(cliente.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertIn('comprobante_deuda_Lucia_Panadera.pdf', resp['Content-Disposition'])
        self.assertIn('1710034065', html)
        self.assertIn('0991234567', html)
        self.assertIn('$2.00', html)

    def test_dos_clientes_con_el_mismo_nombre_no_se_mezclan_ni_dan_error(self):
        uno = self.cliente('Juan Perez', '1710034065', telefono='0991111111')
        dos = self.cliente('Juan Perez', '1713175071', telefono='0992222222')
        self.reservar('Juan Perez')
        resp_uno, html_uno = self.pdf(uno.pk)
        resp_dos, html_dos = self.pdf(dos.pk)
        self.assertEqual((resp_uno.status_code, resp_dos.status_code), (200, 200))
        self.assertIn('1710034065', html_uno)
        self.assertNotIn('1713175071', html_uno)
        self.assertIn('1713175071', html_dos)
        self.assertNotIn('1710034065', html_dos)

    def test_cliente_de_otra_empresa_da_404_y_no_muestra_sus_datos(self):
        ajeno = self.cliente('Beto Cafetero', '1710034065', telefono='0993333333', empresa=self.otra)
        self.reservar('Beto Cafetero')
        self.reservar('Beto Cafetero', empresa=self.otra)
        resp, html = self.pdf(ajeno.pk)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(html, '')

    def test_la_url_recibe_el_id_numerico_del_cliente(self):
        from django.urls import resolve
        self.assertEqual(reverse('generar_comprobante_deuda_pdf', args=[7]), '/ventas/deudas/7/comprobante/')
        self.assertEqual(resolve('/ventas/deudas/7/comprobante/').kwargs, {'cliente_id': 7})

    def test_un_nombre_en_la_url_ya_no_coincide_y_da_404(self):
        self.cliente('Lucia Panadera', '1710034065')
        self.reservar('Lucia Panadera')
        self.assertEqual(self.client.get('/ventas/deudas/Lucia Panadera/comprobante/').status_code, 404)

    def test_id_que_no_existe_da_404(self):
        resp, _ = self.pdf(999999)
        self.assertEqual(resp.status_code, 404)

    def test_cliente_sin_productos_separados_vuelve_a_la_lista_con_aviso(self):
        cliente = self.cliente('Sin Deuda', '1710034065')
        resp, _ = self.pdf(cliente.pk)
        self.assertRedirects(resp, reverse('lista_deudas'), fetch_redirect_response=False)
        self.assertEqual([str(m) for m in get_messages(resp.wsgi_request)], ['No hay productos separados para Sin Deuda'])

    def test_solo_cuenta_los_productos_de_la_empresa(self):
        cliente = self.cliente('Lucia Panadera', '1710034065')
        self.reservar('Lucia Panadera', producto='Baguette')
        self.reservar('Lucia Panadera', producto='Producto ajeno', empresa=self.otra, precio='7.77')
        _, html = self.pdf(cliente.pk)
        self.assertIn('$2.00', html)
        self.assertNotIn('7.77', html)

    def test_la_fecha_de_emision_va_en_hora_local(self):
        cliente = self.cliente('Lucia Panadera', '1710034065')
        self.reservar('Lucia Panadera')
        # 03:30 UTC del 2 de enero son las 22:30 del 1 de enero en Guayaquil (UTC-5).
        with mock.patch('django.utils.timezone.now', return_value=datetime(2026, 1, 2, 3, 30, tzinfo=zona_utc.utc)):
            _, html = self.pdf(cliente.pk)
        self.assertIn('01/01/2026 22:30', html)


class ListaDeudasEnlacesTests(ComprobanteDeudaBase):
    def test_los_botones_usan_el_id_del_cliente(self):
        cliente = self.cliente('Lucia Panadera', '1710034065')
        self.reservar('Lucia Panadera')
        resp = self.client.get(reverse('lista_deudas'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse('generar_comprobante_deuda_pdf', args=[cliente.pk]))

    def test_un_nombre_sin_cliente_registrado_no_ofrece_el_comprobante(self):
        self.reservar('Nombre Suelto')
        resp = self.client.get(reverse('lista_deudas'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Nombre Suelto')
        self.assertNotContains(resp, '/comprobante/')

    def test_no_enlaza_clientes_de_otra_empresa_con_el_mismo_nombre(self):
        ajeno = self.cliente('Lucia Panadera', '1710034065', empresa=self.otra)
        self.reservar('Lucia Panadera')
        resp = self.client.get(reverse('lista_deudas'))
        self.assertNotContains(resp, reverse('generar_comprobante_deuda_pdf', args=[ajeno.pk]))
