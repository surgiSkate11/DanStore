"""Referidos R0b (S9, S12): pantalla «Canjear cupón», cupón manual desde la ficha y permisos del cajero."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import caches
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from productos.models import Producto
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
from ventas.models import RegistroAuditoria

from .models import Cupon
from .servicio import canjear_en_caja, emitir

CLAVE = 'Clave-segura-123'
CEDULA = '0102030405'
NO_ENCONTRADO = 'No encontramos ese cupón en esta tienda.'


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, self.dueno = crear_empresa_con_dueno('vis-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('vis-b')
        self.cuenta = crear_cuenta(self.empresa, 'Luis Mora', '', 'luis@example.com', CLAVE, cedula=CEDULA)
        self.cuenta_otra = crear_cuenta(self.otra, 'Luis Mora', '', 'luis@example.com', CLAVE, cedula=CEDULA)
        self.cliente = Cliente.objects.create(nombre='Luis Mora', ruc_cedula=CEDULA)
        self.cliente.empresas.add(self.empresa, self.otra)
        self.camiseta = Producto.objects.create(empresa=self.empresa, nombre='Camiseta', precio=Decimal('10'),
                                                stock=5, estado='disponible')
        self.client.force_login(self.dueno)

    def empleado(self, nombre, permisos):
        """Empleado de `empresa` cuyo cargo solo tiene los módulos y acciones de `permisos`."""
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre=f'Cargo {nombre}', permisos_detallados=permisos)
        for codigo in permisos:
            cargo.modulos_permitidos.add(ModuloSaaS.objects.get_or_create(codigo=codigo, defaults={'nombre': codigo})[0])
        usuario = User.objects.create_user(nombre, password=CLAVE)
        UserProfile.objects.update_or_create(user=usuario, defaults={'empresa': self.empresa, 'rol': 'employee',
                                                                      'cargo': cargo})
        return usuario

    def cupon(self, empresa=None, cuenta=None, **extra):
        datos = dict(origen='manual', descripcion='Premio de prueba', tipo='productos',
                     productos=[(self.camiseta, 2)] if (empresa or self.empresa) == self.empresa else [])
        if empresa not in (None, self.empresa):
            datos.update(tipo='descuento_fijo', valor=5)
        datos.update(extra)
        return emitir(empresa or self.empresa, cuenta or self.cuenta, **datos)[0]

    def mensajes(self, respuesta):
        """Solo los mensajes que ESTA petición dejó (las respuestas sin seguir acumulan los anteriores en la sesión)."""
        return [str(m) for m in respuesta.wsgi_request._messages._queued_messages]

    def canjear(self, texto):
        return self.client.post(reverse('canjear_cupon'), {'codigo': texto})

    def otorgar(self, cliente=None, **datos):
        base = {'tipo': 'descuento_fijo', 'valor': '5', 'dias': '30', 'descripcion': 'Cortesía'}
        base.update(datos)
        return self.client.post(reverse('otorgar_cupon', args=[(cliente or self.cliente).pk]), base)


class CanjearCuponVistaTests(Base):
    def test_la_pantalla_carga_con_la_camara_y_el_codigo_corto(self):
        respuesta = self.client.get(reverse('canjear_cupon'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'html5-qrcode.min.js')
        self.assertContains(respuesta, 'name="codigo"')
        self.assertContains(respuesta, 'Canjear cupón')

    def test_el_menu_muestra_canjear_cupon_en_ventas_y_lo_marca_activo(self):
        respuesta = self.client.get(reverse('canjear_cupon'))
        self.assertContains(respuesta, f'href="{reverse("canjear_cupon")}" aria-current="page"')

    def test_canje_exitoso_por_codigo_corto_con_toast_y_stock_descontado(self):
        cupon = self.cupon()
        respuesta = self.canjear(f'{cupon.codigo_corto[:4].lower()}-{cupon.codigo_corto[4:]}')
        self.assertRedirects(respuesta, reverse('canjear_cupon'))
        self.assertEqual(self.mensajes(respuesta), ['Cupón canjeado. Entrega al cliente: 2 × Camiseta.'])
        self.assertEqual(Producto.objects.get(pk=self.camiseta.pk).stock, 3)
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).canjeado_por, self.dueno)

    def test_canje_exitoso_por_el_qr_firmado(self):
        cupon = self.cupon()
        self.canjear(cupon.payload_qr)
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'canjeado')

    def test_segundo_canje_y_cupon_de_otra_tienda_dan_su_mensaje_sin_cambiar_nada(self):
        cupon = self.cupon()
        self.canjear(cupon.codigo_corto)
        self.assertEqual(self.mensajes(self.canjear(cupon.codigo_corto)), ['Este cupón ya fue canjeado.'])
        ajeno = self.cupon(self.otra, self.cuenta_otra)
        self.assertEqual(self.mensajes(self.canjear(ajeno.codigo_corto)), [NO_ENCONTRADO])
        self.assertEqual(Cupon.objects.get(pk=ajeno.pk).estado, 'disponible')
        self.assertEqual(Producto.objects.get(pk=self.camiseta.pk).stock, 3)

    def test_cupon_sin_stock_avisa_con_toast_de_error(self):
        cupon = self.cupon()
        Producto.objects.filter(pk=self.camiseta.pk).update(stock=1)
        respuesta = self.canjear(cupon.codigo_corto)
        self.assertEqual(self.mensajes(respuesta), [
            'No se pudo canjear: no hay stock suficiente de «Camiseta» (el cupón pide 2 y solo hay 1). '
            'El cupón sigue disponible.'])
        self.assertEqual(Producto.objects.get(pk=self.camiseta.pk).stock, 1)

    def test_la_pantalla_lista_los_ultimos_canjes_solo_de_la_empresa(self):
        propio = self.cupon(descripcion='Camiseta de regalo')
        self.canjear(propio.codigo_corto)
        ajeno = self.cupon(self.otra, self.cuenta_otra, descripcion='Cupón ajeno')
        canjear_en_caja(self.otra, ajeno.codigo_corto, self.dueno_otra)
        respuesta = self.client.get(reverse('canjear_cupon'))
        self.assertContains(respuesta, 'Camiseta de regalo')
        self.assertNotContains(respuesta, 'Cupón ajeno')
        self.assertNotContains(respuesta, propio.codigo_corto)

    def test_la_entrada_basura_nunca_da_500(self):
        basura = ['', '   ', 'ñandú', '😀' * 50, 'x' * 100000, 'a:b:c', '\x00', "' OR 1=1 --", '<script>alert(1)</script>',
                  self.cupon().payload_qr[:-4] + 'zzzz']
        for texto in basura:
            with self.subTest(repr(texto)[:20]):
                respuesta = self.canjear(texto)
                self.assertEqual(respuesta.status_code, 302)
                self.assertEqual(len(self.mensajes(respuesta)), 1)
        self.assertEqual(self.client.post(reverse('canjear_cupon'), {}).status_code, 302)
        self.assertEqual(Producto.objects.get(pk=self.camiseta.pk).stock, 5)

    def test_hay_limite_de_intentos_por_minuto(self):
        for _ in range(30):
            self.canjear('ZZZZ-ZZZZ')
        self.assertEqual(self.canjear('ZZZZ-ZZZZ').status_code, 429)


class PermisosTests(Base):
    def test_el_cajero_con_solo_ventas_crear_canjea_pero_no_entra_a_pantallas_de_gestion(self):
        cajero = self.empleado('cajero', {'ventas': ['crear']})
        self.client.force_login(cajero)
        cupon = self.cupon()
        self.assertEqual(self.client.get(reverse('canjear_cupon')).status_code, 200)
        respuesta = self.canjear(cupon.codigo_corto)
        self.assertEqual(self.mensajes(respuesta), ['Cupón canjeado. Entrega al cliente: 2 × Camiseta.'])
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).canjeado_por, cajero)
        otro = self.cupon()
        self.assertEqual(self.client.get(reverse('detalle_cliente', args=[self.cliente.pk])).status_code, 403)
        self.assertEqual(self.otorgar().status_code, 403)
        self.assertEqual(self.client.post(reverse('anular_cupon', args=[self.cliente.pk, otro.pk])).status_code, 403)
        self.assertEqual(Cupon.objects.count(), 2)
        self.assertEqual(Cupon.objects.get(pk=otro.pk).estado, 'disponible')

    def test_quien_solo_puede_ver_ventas_no_canjea(self):
        self.client.force_login(self.empleado('mirón', {'ventas': ['ver']}))
        cupon = self.cupon()
        self.assertEqual(self.client.get(reverse('canjear_cupon')).status_code, 403)
        self.assertEqual(self.canjear(cupon.codigo_corto).status_code, 403)
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'disponible')

    def test_sin_sesion_va_al_ingreso_y_el_superadmin_a_su_panel(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('canjear_cupon')).status_code, 302)
        self.assertEqual(self.canjear('ZZZZ-ZZZZ').status_code, 302)
        admin = User.objects.create_superuser('super', 'super@example.com', CLAVE)
        self.client.force_login(admin)
        self.assertRedirects(self.client.get(reverse('canjear_cupon')), reverse('dashboard_saas'),
                             fetch_redirect_response=False)

    def test_un_plan_sin_ventas_no_deja_canjear(self):
        empresa, dueno = crear_empresa_con_dueno('sin-ventas', plan=plan_con_modulos('clientes'))
        self.client.force_login(dueno)
        self.assertNotEqual(self.client.get(reverse('canjear_cupon')).status_code, 200)


class CuponManualTests(Base):
    def test_otorgar_un_cupon_de_descuento_deja_cupon_auditoria_y_toast(self):
        respuesta = self.otorgar(tipo='descuento_pct', valor='10', dias='15', descripcion='Cumpleaños')
        self.assertRedirects(respuesta, reverse('detalle_cliente', args=[self.cliente.pk]))
        cupon = Cupon.objects.get()
        self.assertEqual((cupon.empresa, cupon.cuenta, cupon.origen, cupon.tipo, cupon.valor, cupon.creado_por),
                         (self.empresa, self.cuenta, 'manual', 'descuento_pct', Decimal('10.00'), self.dueno))
        self.assertEqual(cupon.descripcion, 'Cumpleaños')
        self.assertAlmostEqual((cupon.vence_en - timezone.now()).total_seconds(), 15 * 86400, delta=60)
        self.assertEqual(self.mensajes(respuesta), [f'Cupón otorgado a Luis Mora. Vence el '
                                                    f'{timezone.localtime(cupon.vence_en):%d/%m/%Y}.'])
        registro = RegistroAuditoria.objects.get(accion='cupon_otorgado')
        self.assertEqual((registro.empresa, registro.usuario), (self.empresa, self.dueno))
        self.assertNotIn(cupon.token, str(registro.datos))
        self.assertNotIn(cupon.codigo_corto, str(registro.datos))

    def test_otorgar_productos_del_catalogo(self):
        gorra = Producto.objects.create(empresa=self.empresa, nombre='Gorra', precio=1, stock=2, estado='disponible')
        self.otorgar(tipo='productos', productos=[self.camiseta.pk, gorra.pk], cantidad='2', valor='')
        cupon = Cupon.objects.get()
        self.assertEqual(sorted((p.nombre, p.cantidad) for p in cupon.productos.all()), [('Camiseta', 2), ('Gorra', 2)])

    def test_producto_de_otra_empresa_se_rechaza_sin_crear_nada(self):
        ajeno = Producto.objects.create(empresa=self.otra, nombre='Ajeno', precio=1, stock=2, estado='disponible')
        respuesta = self.otorgar(tipo='productos', productos=[ajeno.pk])
        self.assertEqual(self.mensajes(respuesta), ['Alguno de los productos ya no está en tu catálogo. '
                                                    'Actualiza la página e inténtalo de nuevo.'])
        self.assertFalse(Cupon.objects.exists())

    def test_cliente_de_otra_empresa_es_404_y_sin_cuenta_avisa(self):
        ajeno = Cliente.objects.create(nombre='Ajeno', ruc_cedula='1700000001')
        ajeno.empresas.add(self.otra)
        self.assertEqual(self.otorgar(ajeno).status_code, 404)
        sin_cuenta = Cliente.objects.create(nombre='Sin Cuenta', ruc_cedula='1700000002')
        sin_cuenta.empresas.add(self.empresa)
        respuesta = self.otorgar(sin_cuenta)
        self.assertEqual(self.mensajes(respuesta), ['Este cliente aún no tiene cuenta en la tienda. Dale acceso primero.'])
        self.assertFalse(Cupon.objects.exists())

    def test_el_cupon_va_a_la_cuenta_de_esta_empresa_y_no_a_la_de_otra(self):
        self.otorgar()
        self.assertEqual(Cupon.objects.get().cuenta_id, self.cuenta.pk)
        self.assertFalse(Cupon.objects.filter(empresa=self.otra).exists())

    def test_requiere_clientes_editar_y_get_da_405(self):
        self.client.force_login(self.empleado('lector', {'clientes': ['ver', 'crear']}))
        self.assertEqual(self.otorgar().status_code, 403)
        self.client.force_login(self.empleado('editor', {'clientes': ['ver', 'editar']}))
        self.assertEqual(self.otorgar().status_code, 302)
        self.assertEqual(Cupon.objects.count(), 1)
        self.assertEqual(self.client.get(reverse('otorgar_cupon', args=[self.cliente.pk])).status_code, 405)
        cupon = Cupon.objects.get()
        self.assertEqual(self.client.get(reverse('anular_cupon', args=[self.cliente.pk, cupon.pk])).status_code, 405)

    def test_datos_invalidos_dan_mensaje_claro_y_nunca_500(self):
        casos = [
            ('valor texto', dict(valor='abc'), 'El valor del descuento debe ser un número.'),
            ('valor NaN', dict(valor='NaN'), 'El valor del descuento debe ser un número.'),
            ('valor infinito', dict(valor='Infinity'), 'El valor del descuento debe ser un número.'),
            ('valor cero', dict(valor='0'), 'El valor del descuento debe ser mayor que cero.'),
            ('días texto', dict(dias='x'), 'La vigencia debe ser un número de días.'),
            ('días enorme', dict(dias='9' * 40), 'La vigencia debe estar entre 1 y 3650 días.'),
            ('tipo inventado', dict(tipo='regalo'), 'Elige un tipo de cupón válido.'),
            ('sin descripción', dict(descripcion=''), 'Escribe una descripción para el cupón.'),
            ('productos basura', dict(tipo='productos', productos=['abc', '9' * 40]),
             'Alguno de los productos ya no está en tu catálogo. Actualiza la página e inténtalo de nuevo.'),
            ('cantidad texto', dict(tipo='productos', productos=['1'], cantidad='ñ'),
             'La cantidad debe ser un número.'),
        ]
        for nombre, cambios, mensaje in casos:
            with self.subTest(nombre):
                respuesta = self.otorgar(**cambios)
                self.assertEqual(respuesta.status_code, 302)
                self.assertEqual(self.mensajes(respuesta), [mensaje])
        self.assertFalse(Cupon.objects.exists())
        self.assertEqual(self.otorgar(descripcion='ñ😀' * 5000).status_code, 302)  # se recorta, no revienta
        self.assertEqual(len(Cupon.objects.get().descripcion), 200)

    def test_anular_un_cupon_del_cliente(self):
        cupon = self.cupon()
        respuesta = self.client.post(reverse('anular_cupon', args=[self.cliente.pk, cupon.pk]), {'motivo': 'Error'})
        self.assertEqual(self.mensajes(respuesta), ['Cupón anulado.'])
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'anulado')
        respuesta = self.client.post(reverse('anular_cupon', args=[self.cliente.pk, cupon.pk]))
        self.assertEqual(self.mensajes(respuesta), ['Este cupón fue anulado.'])

    def test_no_se_anula_un_cupon_de_otra_empresa(self):
        ajeno = self.cupon(self.otra, self.cuenta_otra)
        respuesta = self.client.post(reverse('anular_cupon', args=[self.cliente.pk, ajeno.pk]))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.mensajes(respuesta), [NO_ENCONTRADO])
        self.assertEqual(Cupon.objects.get(pk=ajeno.pk).estado, 'disponible')


class FichaDelClienteTests(Base):
    def test_la_ficha_lista_los_cupones_del_cliente_con_su_estado(self):
        disponible = self.cupon(descripcion='Cupón disponible')
        canjeado = self.cupon(descripcion='Cupón usado')
        canjear_en_caja(self.empresa, canjeado.codigo_corto, self.dueno)
        vencido = self.cupon(descripcion='Cupón viejo')
        Cupon.objects.filter(pk=vencido.pk).update(vence_en=timezone.now() - timedelta(days=1))
        self.cupon(self.otra, self.cuenta_otra, descripcion='Cupón de otra tienda')
        respuesta = self.client.get(reverse('detalle_cliente', args=[self.cliente.pk]))
        self.assertEqual(respuesta.status_code, 200)
        filas = {c.descripcion: c.estado_texto for c in respuesta.context['cupones']}
        self.assertEqual(filas, {'Cupón disponible': 'Disponible', 'Cupón usado': 'Canjeado', 'Cupón viejo': 'Vencido'})
        for texto in ('Cupón disponible', 'Cupón usado', 'Cupón viejo', 'Canjeado', 'Vencido'):
            self.assertContains(respuesta, texto)
        self.assertNotContains(respuesta, 'Cupón de otra tienda')
        for cupon in (disponible, canjeado, vencido):
            self.assertNotContains(respuesta, cupon.codigo_corto)
            self.assertNotContains(respuesta, cupon.token)

    def test_la_ficha_ofrece_el_formulario_solo_con_cuenta_y_permiso_de_editar(self):
        self.assertContains(self.client.get(reverse('detalle_cliente', args=[self.cliente.pk])),
                            reverse('otorgar_cupon', args=[self.cliente.pk]))
        self.client.force_login(self.empleado('lector', {'clientes': ['ver']}))
        respuesta = self.client.get(reverse('detalle_cliente', args=[self.cliente.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, reverse('otorgar_cupon', args=[self.cliente.pk]))
        self.client.force_login(self.dueno)
        sin_cuenta = Cliente.objects.create(nombre='Sin Cuenta', ruc_cedula='1700000002')
        sin_cuenta.empresas.add(self.empresa)
        self.assertNotContains(self.client.get(reverse('detalle_cliente', args=[sin_cuenta.pk])),
                               reverse('otorgar_cupon', args=[sin_cuenta.pk]))


class AnularLigadoAlClienteTests(Base):
    def test_no_se_anula_por_la_ficha_de_otro_cliente(self):
        from clientes.models import Cliente
        from .models import Cupon
        otro = Cliente.objects.create(nombre='Otra Persona', ruc_cedula='1712345678')
        otro.empresas.add(self.empresa)
        cupon = self.cupon()
        self.client.force_login(self.dueno)
        self.client.post(reverse('anular_cupon', args=[otro.pk, cupon.pk]), {'motivo': 'x'})
        self.assertEqual(Cupon.objects.get(pk=cupon.pk).estado, 'disponible')
