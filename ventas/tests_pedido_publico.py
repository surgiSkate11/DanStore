"""Sprint 1 / T3 (3.12.0): pedido público desde la tienda (S2, S4, S10, S14, S15) y página del pedido (S5)."""
import json
import uuid
from datetime import datetime
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.cache import caches
from django.db.models import QuerySet
from django.test import Client, TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.models import CuentaBancaria, Empresa, HorarioAtencion
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto, TipoProducto
from ventas.models import ConfiguracionFactura, DetalleVenta, Venta

QUITO = ZoneInfo('America/Guayaquil')
# "Ahora" fijo: lunes 23 de noviembre de 2026, 10:00 (hora de Guayaquil).
AHORA = datetime(2026, 11, 23, 10, 0, tzinfo=QUITO)
MISMO_DIA = '2026-11-23T15:00'
OTRO_DIA = '2026-11-24T12:00'
IP = '203.0.113.50'


class PedidoBase(TestCase):
    """Empresa con IVA 15 %, horario inicial (lunes a domingo 08:00-18:00), un producto de $5.00 y reloj fijo."""

    def setUp(self):
        caches['ratelimit'].clear()
        self.addCleanup(caches['ratelimit'].clear)
        self.empresa, self.dueno = crear_empresa_con_dueno('panaderia')
        # Tienda T4a: estas pruebas son del pedido sin cuenta; la cuenta obligatoria se prueba en tests_checkout_tienda.
        from empresas.models import AjustesTienda, ZonaEnvio
        AjustesTienda.objects.create(empresa=self.empresa, exige_cuenta=False)
        # Zona sin costo: los pedidos a domicilio de estas pruebas no cambian su total (Tienda T4a).
        self.zona = ZonaEnvio.objects.create(empresa=self.empresa, nombre='Centro', costo=Decimal('0'))
        # El reloj se congela después de crear la suscripción (vence a 30 días del reloj real).
        reloj = mock.patch('django.utils.timezone.now', return_value=AHORA)
        reloj.start()
        self.addCleanup(reloj.stop)
        # Ventana fija del límite de intentos: si cambiara el minuto a mitad de la prueba se reiniciaría.
        limite = mock.patch('django_ratelimit.core.time')
        limite.start().time.return_value = 1_700_000_000.0
        self.addCleanup(limite.stop)
        ConfiguracionFactura.objects.update_or_create(
            empresa=self.empresa, defaults={'porcentaje_iva': Decimal('15.00')},
        )
        self.tipo = TipoProducto.objects.create(empresa=self.empresa, nombre='Pan')
        self.pan = self.crear_producto(self.empresa, 'Pan de yuca', '5.00', stock=10)
        self.url = reverse('pedido_crear', args=[self.empresa.slug])

    def crear_producto(self, empresa, nombre, precio, stock=10, estado='disponible'):
        tipo, _ = TipoProducto.objects.get_or_create(empresa=empresa, nombre='Pan')
        return Producto.objects.create(
            empresa=empresa, nombre=nombre, tipo_producto=tipo,
            precio=Decimal(precio), stock=stock, estado=estado,
        )

    def datos(self, producto=None, cantidad=1, **extra):
        producto = producto or self.pan
        datos = {
            f'cantidad_{producto.id}': str(cantidad),
            'nombre': 'María Pérez', 'telefono': '0991234567', 'cedula': '',
            'tipo_entrega': 'retiro', 'direccion_entrega': '',
            'fecha_hora_entrega': MISMO_DIA, 'metodo_pago': 'transferencia',
            'zona': str(self.zona.pk) if getattr(self, 'zona', None) else '',
        }
        datos.update(extra)
        return datos

    def enviar(self, datos=None, url=None, **extra):
        extra.setdefault('REMOTE_ADDR', IP)
        return self.client.post(url or self.url, self.datos() if datos is None else datos, **extra)

    def cuentas(self):
        return {
            'ventas': Venta.objects.count(),
            'detalles': DetalleVenta.objects.count(),
            'clientes': Cliente.objects.count(),
        }

    def assertNadaCreado(self, antes):
        self.assertEqual(self.cuentas(), antes)

    def errores(self, respuesta, status=400):
        self.assertEqual(respuesta.status_code, status, respuesta.content[:300])
        self.assertEqual(respuesta['Content-Type'], 'application/json', respuesta.content[:400])
        cuerpo = respuesta.json()
        self.assertFalse(cuerpo['ok'])
        return cuerpo['errores']

    def cerrar(self, dia_semana):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=dia_semana).update(
            abierto=False, apertura=None, cierre=None)


class CrearPedidoTests(PedidoBase):
    """S2: el pedido se crea en el servidor, con precios, IVA y total calculados desde Producto."""

    def test_pedido_valido_nace_pendiente_pago_en_canal_tienda_con_iva_al_final(self):
        respuesta = self.enviar()
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get()
        self.assertEqual(venta.empresa, self.empresa)
        self.assertEqual(venta.canal, 'tienda')
        self.assertEqual(venta.estado, 'pendiente_pago')
        self.assertEqual(venta.metodo_pago, 'transferencia')
        self.assertEqual(venta.subtotal, Decimal('5.00'))
        self.assertEqual(venta.porcentaje_iva, Decimal('15.00'))
        self.assertEqual(venta.iva, Decimal('0.75'))
        self.assertEqual(venta.descuento, Decimal('0.00'))
        self.assertEqual(venta.envio, Decimal('0.00'))
        self.assertEqual(venta.total, Decimal('5.75'))
        self.assertEqual(venta.nombre_cliente, 'María Pérez')
        self.assertEqual(venta.telefono_contacto, '0991234567')
        self.assertEqual(venta.numero_factura, 'FAC-000001')
        self.assertEqual(venta.fecha_hora_entrega, datetime(2026, 11, 23, 15, 0, tzinfo=QUITO))

    def test_la_respuesta_lleva_la_url_de_la_pagina_del_pedido_por_token(self):
        respuesta = self.enviar()
        venta = Venta.objects.get()
        cuerpo = respuesta.json()
        self.assertTrue(cuerpo['ok'])
        self.assertEqual(cuerpo['url'], reverse('pedido_publico', args=[self.empresa.slug, venta.token]))
        self.assertEqual(cuerpo['numero'], venta.numero_factura)
        self.assertNotIn(f'/{venta.id}/', cuerpo['url'])

    def test_una_fila_de_detalle_por_unidad_y_el_iva_va_sobre_el_subtotal(self):
        otro = self.crear_producto(self.empresa, 'Café', '2.50')
        datos = self.datos(cantidad=3)
        datos[f'cantidad_{otro.id}'] = '2'
        self.assertEqual(self.enviar(datos).status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual(venta.detalles.filter(producto=self.pan).count(), 3)
        self.assertEqual(venta.detalles.filter(producto=otro).count(), 2)
        self.assertEqual(DetalleVenta.objects.count(), 5)
        self.assertEqual(venta.subtotal, Decimal('20.00'))  # 3 × 5.00 + 2 × 2.50
        self.assertEqual(venta.iva, Decimal('3.00'))
        self.assertEqual(venta.total, Decimal('23.00'))

    def test_los_precios_enviados_por_el_navegador_se_ignoran(self):
        datos = self.datos(cantidad=2)
        datos.update({
            f'precio_{self.pan.id}': '0.01', 'precio': '0.01', 'precio_unitario': '0.01',
            'subtotal': '0.01', 'iva': '0.00', 'total': '0.02', 'descuento': '4.00', 'envio': '0',
        })
        self.assertEqual(self.enviar(datos).status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual(venta.detalles.first().precio_unitario, Decimal('5.00'))
        self.assertEqual(venta.subtotal, Decimal('10.00'))
        self.assertEqual(venta.descuento, Decimal('0.00'))
        self.assertEqual(venta.total, Decimal('11.50'))

    def test_el_stock_no_se_descuenta_al_crear_el_pedido(self):
        self.assertEqual(self.enviar(self.datos(cantidad=4)).status_code, 201)
        self.pan.refresh_from_db()
        self.assertEqual(self.pan.stock, 10)
        self.assertEqual(self.pan.estado, 'disponible')

    def test_el_numero_de_factura_no_se_repite_entre_pedidos(self):
        for _ in range(3):
            self.assertEqual(self.enviar().status_code, 201)
        numeros = list(Venta.objects.order_by('id').values_list('numero_factura', flat=True))
        self.assertEqual(numeros, ['FAC-000001', 'FAC-000002', 'FAC-000003'])

    def test_pedido_a_domicilio_con_direccion_y_transferencia_es_valido(self):
        respuesta = self.enviar(self.datos(tipo_entrega='domicilio', direccion_entrega='Av. 9 de Octubre 123'))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get()
        self.assertEqual(venta.tipo_entrega, 'domicilio')
        self.assertEqual(venta.direccion_entrega, 'Av. 9 de Octubre 123')

    def test_pedido_para_otro_dia_dentro_del_horario_es_valido(self):
        self.assertEqual(self.enviar(self.datos(fecha_hora_entrega=OTRO_DIA)).status_code, 201)
        self.assertEqual(Venta.objects.get().fecha_hora_entrega, datetime(2026, 11, 24, 12, 0, tzinfo=QUITO))

    def test_carrito_vacio_se_rechaza(self):
        antes = self.cuentas()
        datos = self.datos()
        del datos[f'cantidad_{self.pan.id}']
        errores = self.errores(self.enviar(datos))
        self.assertEqual(errores['productos'], ['Agrega al menos un producto al pedido.'])
        self.assertNadaCreado(antes)

    def test_cantidades_invalidas_se_rechazan(self):
        antes = self.cuentas()
        for valor in ('0', '-1', 'abc', '1.5', ''):
            with self.subTest(cantidad=valor):
                errores = self.errores(self.enviar(self.datos(cantidad=valor)))
                self.assertIn('productos', errores)
        self.assertNadaCreado(antes)

    def test_solo_acepta_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(Venta.objects.count(), 0)

    def test_exige_token_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        respuesta = cliente.post(self.url, self.datos(), REMOTE_ADDR=IP)
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(Venta.objects.count(), 0)

    def test_con_token_csrf_valido_el_pedido_se_crea(self):
        cliente = Client(enforce_csrf_checks=True)
        pagina = cliente.get(reverse('tienda_publica', args=[self.empresa.slug]))
        token = pagina.cookies['csrftoken'].value
        respuesta = cliente.post(self.url, {**self.datos(), 'csrfmiddlewaretoken': token}, REMOTE_ADDR=IP)
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        self.assertEqual(Venta.objects.count(), 1)


class ProductosInvalidosTests(PedidoBase):
    """S2: producto inexistente, de otra empresa, no disponible o sin stock → error claro y nada creado."""

    def assertRechazado(self, datos, mensaje):
        antes = self.cuentas()
        errores = self.errores(self.enviar(datos))
        self.assertIn(mensaje, errores['productos'])
        self.assertNadaCreado(antes)

    def test_producto_inexistente(self):
        self.assertRechazado(
            {**self.datos(), 'cantidad_999999': '1'},
            'Uno de los productos del carrito ya no está disponible.',
        )

    def test_producto_de_otra_empresa_no_se_acepta_ni_se_revela(self):
        otra, _ = crear_empresa_con_dueno('rival')
        ajeno = self.crear_producto(otra, 'Secreto ajeno', '1.00')
        antes = self.cuentas()
        respuesta = self.enviar({**self.datos(), f'cantidad_{ajeno.id}': '1'})
        errores = self.errores(respuesta)
        self.assertEqual(errores['productos'], ['Uno de los productos del carrito ya no está disponible.'])
        self.assertNotIn('Secreto ajeno', respuesta.content.decode())
        self.assertNadaCreado(antes)

    def test_producto_no_disponible(self):
        reservado = self.crear_producto(self.empresa, 'Torta', '9.00', estado='reservado')
        self.assertRechazado(
            self.datos(reservado), 'El producto "Torta" ya no está disponible.',
        )

    def test_producto_agotado(self):
        agotado = self.crear_producto(self.empresa, 'Pastel', '9.00', stock=0)
        self.assertRechazado(self.datos(agotado), 'El producto "Pastel" está agotado.')

    def test_cantidad_mayor_al_stock(self):
        self.assertRechazado(
            self.datos(self.pan, cantidad=11), 'Solo quedan 10 unidades de "Pan de yuca".',
        )

    def test_un_producto_malo_cancela_todo_el_pedido(self):
        agotado = self.crear_producto(self.empresa, 'Pastel', '9.00', stock=0)
        self.assertRechazado(
            {**self.datos(), f'cantidad_{agotado.id}': '1'}, 'El producto "Pastel" está agotado.',
        )


class ClienteDelPedidoTests(PedidoBase):
    """S4: consumidor final, cédula existente (sin modificarla ni revelarla) y cédula nueva."""

    def test_sin_cedula_usa_el_consumidor_final_de_la_configuracion(self):
        ConfiguracionFactura.objects.filter(empresa=self.empresa).update(
            id_consumidor_final='9999999999', texto_consumidor_final='CONSUMIDOR FINAL',
        )
        self.assertEqual(self.enviar().status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual(venta.cliente.ruc_cedula, '9999999999')
        self.assertIn(self.empresa, venta.cliente.empresas.all())
        self.assertEqual(venta.ruc_cliente, '9999999999')
        self.assertEqual(venta.nombre_cliente, 'María Pérez')
        # El consumidor final es una sola fila: nunca se renombra con el nombre del pedido.
        self.assertEqual(venta.cliente.nombre, 'CONSUMIDOR FINAL')

    def test_dos_pedidos_sin_cedula_reutilizan_el_mismo_consumidor_final(self):
        self.enviar()
        self.enviar(self.datos(nombre='Otra Persona'))
        # Tienda T5: la configuración por defecto usa los 13 nueves del SRI.
        self.assertEqual(Cliente.objects.filter(ruc_cedula='9999999999999').count(), 1)
        self.assertEqual(Venta.objects.count(), 2)

    def test_cedula_de_otra_empresa_no_se_vincula_ni_revela_datos(self):
        # Revisión GGA (aislamiento): la ficha Cliente se comparte por cédula entre empresas; el pedido de A no la
        # vincula a A (como el mostrador). La venta guarda la cédula y los datos que escribió el cliente.
        otra, _ = crear_empresa_con_dueno('rival')
        existente = Cliente.objects.create(
            nombre='Persona Secreta', ruc_cedula='0912345675', email='secreta@example.com',
            telefono='0987000111', direccion='Calle Reservada 99', notas='nota privada',
        )
        existente.empresas.add(otra)
        antes = {
            campo: getattr(existente, campo)
            for campo in ('nombre', 'ruc_cedula', 'email', 'telefono', 'direccion', 'notas')
        }
        valores_antes = Cliente.objects.filter(pk=existente.pk).values().get()
        respuesta = self.enviar(self.datos(cedula='0912345675', nombre='Otro Nombre', telefono='0999999999'))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        existente.refresh_from_db()
        self.assertEqual({campo: getattr(existente, campo) for campo in antes}, antes)
        self.assertEqual(Cliente.objects.filter(pk=existente.pk).values().get(), valores_antes)
        self.assertCountEqual(existente.empresas.all(), [otra])
        venta = Venta.objects.get()
        self.assertNotEqual(venta.cliente, existente)
        self.assertEqual(venta.ruc_cliente, '0912345675')
        self.assertEqual(venta.nombre_cliente, 'Otro Nombre')
        self.assertEqual(venta.telefono_contacto, '0999999999')
        # El dueño de A tampoco ve los datos de B en el detalle de la venta.
        self.client.force_login(self.dueno)
        detalle = self.client.get(reverse('detalle_venta', args=[venta.pk])).content.decode()
        for secreto in ('Persona Secreta', 'secreta@example.com', '0987000111'):
            self.assertNotIn(secreto, detalle)
        self.assertIn('0999999999', detalle)
        contenido = respuesta.content.decode()
        for secreto in ('Persona Secreta', 'secreta@example.com', '0987000111', 'Calle Reservada', 'nota privada'):
            self.assertNotIn(secreto, contenido)
        pagina = self.client.get(respuesta.json()['url']).content.decode()
        for secreto in ('Persona Secreta', 'secreta@example.com', '0987000111', 'Calle Reservada', 'nota privada'):
            self.assertNotIn(secreto, pagina)

    def test_cedula_nueva_crea_el_cliente_y_lo_vincula_a_la_empresa(self):
        respuesta = self.enviar(self.datos(cedula='0923456784'))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        cliente = Cliente.objects.get(ruc_cedula='0923456784')
        self.assertEqual(cliente.nombre, 'María Pérez')
        self.assertEqual(cliente.telefono, '0991234567')
        self.assertIn(self.empresa, cliente.empresas.all())
        venta = Venta.objects.get()
        self.assertEqual(venta.cliente, cliente)
        self.assertEqual(venta.ruc_cliente, '0923456784')

    def test_pedido_rechazado_no_crea_el_cliente_nuevo(self):
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(cedula='0923456784', tipo_entrega='domicilio')))
        self.assertIn('direccion_entrega', errores)
        self.assertNadaCreado(antes)
        self.assertFalse(Cliente.objects.filter(ruc_cedula='0923456784').exists())

    def test_nombre_y_telefono_son_obligatorios(self):
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(nombre='  ', telefono='')))
        self.assertIn('nombre', errores)
        self.assertIn('telefono', errores)
        self.assertNadaCreado(antes)

    def test_cedula_con_caracteres_invalidos_se_rechaza(self):
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(cedula='09<script>')))
        self.assertIn('cedula', errores)
        self.assertNadaCreado(antes)


class ReglasDeEntregaYPagoTests(PedidoBase):
    """S14 y S15: las reglas de Venta.clean() se aplican con full_clean() y se muestran en español."""

    def assertRechazado(self, datos, campo, mensaje):
        antes = self.cuentas()
        errores = self.errores(self.enviar(datos))
        self.assertEqual(errores[campo], [mensaje])
        self.assertNadaCreado(antes)

    def test_domicilio_sin_direccion(self):
        self.assertRechazado(
            self.datos(tipo_entrega='domicilio', direccion_entrega='  '),
            'direccion_entrega', 'La dirección es obligatoria para la entrega a domicilio.',
        )

    def test_domicilio_con_efectivo(self):
        self.assertRechazado(
            self.datos(tipo_entrega='domicilio', direccion_entrega='Calle 1', metodo_pago='efectivo'),
            'metodo_pago',
            'El pago en efectivo solo está disponible para retiro; con entrega a domicilio se paga por transferencia.',
        )

    def test_fecha_pasada(self):
        self.assertRechazado(
            self.datos(fecha_hora_entrega='2026-11-23T09:00'),
            'fecha_hora_entrega', 'La fecha y hora de entrega ya pasó.',
        )

    def test_fecha_obligatoria(self):
        self.assertRechazado(
            self.datos(fecha_hora_entrega=''),
            'fecha_hora_entrega', 'Elige la fecha y hora de entrega.',
        )

    def test_dia_cerrado(self):
        self.cerrar(1)  # martes; OTRO_DIA es martes 24
        self.assertRechazado(
            self.datos(fecha_hora_entrega=OTRO_DIA),
            'fecha_hora_entrega', 'El negocio está cerrado los martes.',
        )

    def test_hora_fuera_de_horario(self):
        self.assertRechazado(
            self.datos(fecha_hora_entrega='2026-11-24T20:00'),
            'fecha_hora_entrega', 'Elige una hora entre 08:00 y 18:00.',
        )

    def test_metodo_o_tipo_de_entrega_desconocido(self):
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(metodo_pago='tarjeta', tipo_entrega='dron')))
        self.assertIn('metodo_pago', errores)
        self.assertIn('tipo_entrega', errores)
        self.assertNadaCreado(antes)

    def test_efectivo_con_retiro_es_valido_y_nace_pendiente_pago(self):
        respuesta = self.enviar(self.datos(metodo_pago='efectivo'))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get()
        self.assertEqual(venta.metodo_pago, 'efectivo')
        self.assertEqual(venta.estado, 'pendiente_pago')


class EntradasHostilesTests(PedidoBase):
    """D1: cantidades e ids gigantes dan 400 (no 500) y no crean nada; los campos de más se ignoran."""

    def test_cantidad_con_miles_de_digitos_no_da_500(self):
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(cantidad='9' * 5000)))
        self.assertEqual(errores['productos'], ['El pedido no puede tener más de 100 unidades en total.'])
        self.assertNadaCreado(antes)

    def test_cantidad_de_mas_de_nueve_digitos_se_rechaza(self):
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(cantidad='1' + '0' * 9)))
        self.assertEqual(errores['productos'], ['El pedido no puede tener más de 100 unidades en total.'])
        self.assertNadaCreado(antes)

    def test_id_de_producto_gigante_no_da_500(self):
        antes = self.cuentas()
        for identificador in ('9' * 19, '1' + '0' * 9, '9' * 100):
            with self.subTest(digitos=len(identificador)):
                datos = {**self.datos(), f'cantidad_{identificador}': '1'}
                errores = self.errores(self.enviar(datos))
                self.assertEqual(errores['productos'], ['Uno de los productos del carrito ya no está disponible.'])
        self.assertNadaCreado(antes)

    def test_nombre_de_campo_de_miles_de_digitos_responde_400_y_no_crea_nada(self):
        # Django corta este caso antes de llegar a la vista (400 propio, no 500).
        antes = self.cuentas()
        respuesta = self.enviar({**self.datos(), 'cantidad_' + '9' * 5000: '1'})
        self.assertEqual(respuesta.status_code, 400)
        self.assertNadaCreado(antes)

    def test_precios_y_campos_de_mas_del_navegador_se_ignoran(self):
        otra, _ = crear_empresa_con_dueno('rival')
        datos = self.datos()
        datos.update({
            f'precio_{self.pan.id}': '0.01', 'precio': '0.01', 'total': '0.01', 'subtotal': '0.01', 'iva': '0',
            'estado': 'pagado', 'canal': 'mostrador', 'empresa': str(otra.id), 'empresa_id': str(otra.id),
            'descuento': '4.00', 'envio': '0', 'otros_gastos': '0', 'porcentaje_iva': '0',
            'numero_factura': 'FAC-999999', 'token': str(uuid.uuid4()),
        })
        self.assertEqual(self.enviar(datos).status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual(venta.total, Decimal('5.75'))
        self.assertEqual(venta.estado, 'pendiente_pago')
        self.assertEqual(venta.canal, 'tienda')
        self.assertEqual(venta.empresa, self.empresa)
        self.assertEqual(venta.numero_factura, 'FAC-000001')
        self.assertEqual(venta.porcentaje_iva, Decimal('15.00'))
        self.assertEqual(venta.descuento, Decimal('0.00'))

    def test_producto_con_precio_cero_se_rechaza(self):
        gratis = self.crear_producto(self.empresa, 'Regalo', '0.00')
        antes = self.cuentas()
        errores = self.errores(self.enviar(self.datos(gratis)))
        self.assertEqual(errores['productos'], ['El producto "Regalo" no se puede pedir en línea porque no tiene precio.'])
        self.assertNadaCreado(antes)

    def test_un_producto_sin_precio_cancela_todo_el_pedido(self):
        gratis = self.crear_producto(self.empresa, 'Regalo', '0.00')
        antes = self.cuentas()
        errores = self.errores(self.enviar({**self.datos(), f'cantidad_{gratis.id}': '1'}))
        self.assertIn('El producto "Regalo" no se puede pedir en línea porque no tiene precio.', errores['productos'])
        self.assertNadaCreado(antes)


class NumeroDeFacturaConcurrenteTests(PedidoBase):
    """D2: el número se genera con la fila de la empresa bloqueada, para serializar pedidos simultáneos.

    La concurrencia real solo se puede probar en PostgreSQL: SQLite no emite FOR UPDATE ni tiene escrituras
    simultáneas. Estas pruebas verifican el orden de los bloqueos y que la numeración siga siendo correlativa.
    """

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

    def assertEmpresaBloqueadaAntesQueLasVentas(self, bloqueados):
        self.assertIn(Empresa, bloqueados)
        self.assertIn(Venta, bloqueados)
        self.assertLess(bloqueados.index(Empresa), bloqueados.index(Venta))

    def test_el_pedido_publico_bloquea_la_fila_de_la_empresa_antes_de_leer_la_ultima_venta(self):
        bloqueados = self.espiar_bloqueos()
        self.assertEqual(self.enviar().status_code, 201)
        self.assertEmpresaBloqueadaAntesQueLasVentas(bloqueados)

    def test_la_venta_de_mostrador_tambien_bloquea_la_fila_de_la_empresa(self):
        self.client.force_login(self.dueno)
        bloqueados = self.espiar_bloqueos()
        datos = {
            'cliente_id': '', 'nombre_cliente': 'Luis', 'productos': [str(self.pan.id)],
            'descuento': '0', 'envio': '0', 'otros_gastos': '0', 'descripcion_otros': '', 'notas': '',
            'metodo_pago': 'efectivo', 'ruc_cliente': '',
        }
        self.client.post(reverse('crear_venta'), datos)
        self.assertEqual(Venta.objects.get().numero_factura, 'FAC-000001')
        self.assertEmpresaBloqueadaAntesQueLasVentas(bloqueados)

    def test_la_numeracion_continua_despues_de_la_ultima_venta_de_la_empresa(self):
        cliente = Cliente.objects.create(nombre='Previo', ruc_cedula='0911111111')
        Venta.objects.create(empresa=self.empresa, cliente=cliente, numero_factura='FAC-000007')
        otra, _ = crear_empresa_con_dueno('rival')
        Venta.objects.create(empresa=otra, cliente=cliente, numero_factura='FAC-000040')
        for _ in range(2):
            self.assertEqual(self.enviar().status_code, 201)
        numeros = list(Venta.objects.filter(empresa=self.empresa, canal='tienda').order_by('id')
                       .values_list('numero_factura', flat=True))
        self.assertEqual(numeros, ['FAC-000008', 'FAC-000009'])

    def test_la_numeracion_de_la_primera_venta_sin_filas_previas_empieza_en_uno(self):
        self.assertEqual(Venta.objects.count(), 0)
        self.enviar()
        self.assertEqual(Venta.objects.get().numero_factura, 'FAC-000001')


class PaginaDelPedidoTests(PedidoBase):
    """S5 (partes de T3) y S14: la página se abre solo por token y muestra lo que corresponde al pago."""

    def setUp(self):
        super().setUp()
        CuentaBancaria.objects.create(
            empresa=self.empresa, banco='Banco Pichincha', tipo='ahorros', numero='2200123456', titular='Panadería SA',
        )
        CuentaBancaria.objects.create(
            empresa=self.empresa, banco='Banco Inactivo', tipo='ahorros', numero='3300999999',
            titular='Ya no', activa=False,
        )
        otra, _ = crear_empresa_con_dueno('rival')
        CuentaBancaria.objects.create(
            empresa=otra, banco='Banco Rival', tipo='corriente', numero='4400555555', titular='Rival SA',
        )

    def pedido(self, **extra):
        respuesta = self.enviar(self.datos(cantidad=2, **extra))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        return Venta.objects.latest('id')

    def pagina(self, venta, slug=None):
        return self.client.get(reverse('pedido_publico', args=[slug or self.empresa.slug, venta.token]))

    def test_transferencia_muestra_estado_detalle_iva_total_y_solo_las_cuentas_activas_de_la_empresa(self):
        venta = self.pedido()
        respuesta = self.pagina(venta)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Recibido')  # Tienda T4b: nombre para el cliente
        self.assertContains(respuesta, 'Pan de yuca')
        self.assertContains(respuesta, 'FAC-000001')
        self.assertContains(respuesta, '$10.00')   # subtotal 2 × 5.00
        self.assertContains(respuesta, '$1.50')    # IVA 15 %
        self.assertContains(respuesta, '$11.50')   # total
        self.assertContains(respuesta, 'Banco Pichincha')
        self.assertContains(respuesta, '2200123456')
        self.assertContains(respuesta, 'Panadería SA')
        self.assertNotContains(respuesta, 'Banco Inactivo')
        self.assertNotContains(respuesta, 'Banco Rival')
        self.assertNotContains(respuesta, 'Pagas al retirar')

    def test_efectivo_muestra_pagas_al_retirar_y_ninguna_cuenta(self):
        venta = self.pedido(metodo_pago='efectivo')
        respuesta = self.pagina(venta)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Pagas al retirar')
        self.assertContains(respuesta, '$11.50')
        self.assertNotContains(respuesta, 'Banco Pichincha')
        self.assertNotContains(respuesta, '2200123456')

    def test_token_de_otra_empresa_en_este_slug_responde_404(self):
        venta = self.pedido()
        otra = crear_empresa_con_dueno('rival-2')[0]
        self.assertEqual(self.pagina(venta, slug=otra.slug).status_code, 404)
        self.assertEqual(self.pagina(venta, slug='no-existe').status_code, 404)

    def test_token_inexistente_o_id_numerico_responde_404(self):
        venta = self.pedido()
        falso = self.client.get(reverse('pedido_publico', args=[self.empresa.slug, uuid.uuid4()]))
        self.assertEqual(falso.status_code, 404)
        por_id = self.client.get(f'/tienda/{self.empresa.slug}/pedido/{venta.id}/')
        self.assertEqual(por_id.status_code, 404)

    def test_una_venta_de_mostrador_no_se_ve_por_la_pagina_del_pedido(self):
        venta = self.pedido()
        Venta.objects.filter(pk=venta.pk).update(canal='mostrador')
        self.assertEqual(self.pagina(venta).status_code, 404)

    def test_deja_marcado_el_lugar_del_formulario_del_comprobante(self):
        # T4 pondrá aquí la subida del comprobante; T3 solo reserva el sitio en la plantilla.
        plantilla = self.pagina(self.pedido()).templates[0].name
        self.assertEqual(plantilla, 'ventas/pedido_publico.html')

    def test_la_pagina_no_se_guarda_en_cache_compartida(self):
        respuesta = self.pagina(self.pedido())
        self.assertIn('no-store', respuesta['Cache-Control'])


class LimiteYSuspensionTests(PedidoBase):
    """S10: 10 pedidos por minuto por IP; una empresa suspendida no recibe pedidos."""

    def test_el_pedido_once_desde_la_misma_ip_recibe_429(self):
        for numero in range(1, 11):
            self.assertNotEqual(self.enviar().status_code, 429, f'El intento {numero} no debe limitarse')
        respuesta = self.enviar()
        self.assertEqual(respuesta.status_code, 429)
        self.assertEqual(Venta.objects.count(), 10)

    def test_otra_ip_no_comparte_el_contador(self):
        for _ in range(10):
            self.enviar()
        self.assertEqual(self.enviar(REMOTE_ADDR='203.0.113.99').status_code, 201)

    def test_la_ip_sale_de_obtener_ip_cliente_y_no_de_cabeceras_falsificables(self):
        # Sin X-Forwarded-For de un proxy, un CF-Connecting-IP inventado no esquiva el límite.
        for numero in range(10):
            self.enviar(HTTP_CF_CONNECTING_IP=f'198.51.100.{numero}')
        respuesta = self.enviar(HTTP_CF_CONNECTING_IP='198.51.100.200')
        self.assertEqual(respuesta.status_code, 429)

    def test_variar_el_primer_valor_de_x_forwarded_for_no_esquiva_el_limite(self):
        # El primer valor lo escribe el cliente; el límite usa el último, que agrega el proxy.
        for numero in range(10):
            self.enviar(HTTP_X_FORWARDED_FOR=f'198.51.100.{numero}, 203.0.113.77')
        respuesta = self.enviar(HTTP_X_FORWARDED_FOR='198.51.100.200, 203.0.113.77')
        self.assertEqual(respuesta.status_code, 429)

    def test_empresa_sin_suscripcion_no_recibe_pedidos(self):
        sin_sub, _ = crear_empresa_con_dueno('suspendida', suscripcion=False)
        self.crear_producto(sin_sub, 'Pan', '5.00')
        producto = Producto.objects.get(empresa=sin_sub)
        antes = self.cuentas()
        respuesta = self.enviar(self.datos(producto), url=reverse('pedido_crear', args=[sin_sub.slug]))
        errores = self.errores(respuesta, status=403)
        self.assertEqual(errores['__all__'], ['Esta tienda no está recibiendo pedidos por ahora.'])
        self.assertNadaCreado(antes)

    def test_empresa_desactivada_no_recibe_pedidos(self):
        self.empresa.activa = False
        self.empresa.save(update_fields=['activa'])
        antes = self.cuentas()
        self.errores(self.enviar(), status=403)
        self.assertNadaCreado(antes)

    def test_slug_inexistente_responde_404(self):
        respuesta = self.enviar(url=reverse('pedido_crear', args=['no-existe']))
        self.assertEqual(respuesta.status_code, 404)


class TiendaPublicaSigueFuncionandoTests(PedidoBase):
    """PRESERVE: la tienda pública sigue renderizando con su carrito (sin botón de WhatsApp para pedir, Pulido T2)."""

    def test_la_tienda_publica_renderiza_con_su_carrito(self):
        respuesta = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(respuesta.context['suspendida'])
        self.assertContains(respuesta, 'Hacer pedido')  # Pulido T2: ya no hay «Pedir por WhatsApp»
        self.assertContains(respuesta, 'Pan de yuca')

    def test_la_tienda_publica_apunta_el_formulario_a_la_ruta_del_pedido_con_csrf(self):
        respuesta = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertContains(respuesta, f'action="{self.url}"')
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')
        self.assertContains(respuesta, 'name="metodo_pago"')
        self.assertContains(respuesta, 'name="fecha_hora_entrega"')

    def test_la_tienda_muestra_el_porcentaje_de_iva_del_negocio_para_el_desglose(self):
        respuesta = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertEqual(respuesta.context['porcentaje_iva'], Decimal('15.00'))

    def test_la_tienda_suspendida_no_ofrece_el_formulario(self):
        sin_sub, _ = crear_empresa_con_dueno('suspendida', suscripcion=False)
        respuesta = self.client.get(reverse('tienda_publica', args=[sin_sub.slug]))
        self.assertTrue(respuesta.context['suspendida'])
        self.assertNotContains(respuesta, 'name="fecha_hora_entrega"')

    def test_la_venta_de_mostrador_sigue_naciendo_completada(self):
        self.client.force_login(self.dueno)
        datos = {
            'cliente_id': '', 'nombre_cliente': 'Luis', 'productos': [str(self.pan.id)],
            'descuento': '0', 'envio': '0', 'otros_gastos': '0', 'descripcion_otros': '', 'notas': '',
            'metodo_pago': 'efectivo', 'ruc_cliente': '',
        }
        self.client.post(reverse('crear_venta'), datos)
        venta = Venta.objects.get()
        self.assertEqual((venta.canal, venta.estado), ('mostrador', 'completada'))
        self.assertEqual(venta.total, Decimal('5.75'))
