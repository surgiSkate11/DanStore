"""Pruebas del aviso de pedido pagado (4.3.0): S3, S4 y S6.

Nunca se llama a Meta: todas las clases usan el adaptador falso (`WhatsAppFalso`) y la pausa entre
reintentos va simulada para que las pruebas no esperen.
"""
from datetime import datetime, timezone as utc
from unittest import mock

from django.contrib import admin
from django.contrib.auth.models import User
from django.db import transaction
from django.test import RequestFactory, override_settings

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from ventas import tests_panel_pedidos as panel
from ventas.models import Venta
from ventas.pedidos import aplicar_accion_pedido

from . import avisos
from .adaptadores.whatsapp import ErrorPermanente, ErrorTemporal, WhatsAppFalso
from .admin import AvisoPedidoAdmin
from .models import AvisoPedido, CanalWhatsApp

TOKEN = 'tok-falso-123'
NUMERO_DUENO = '593991234567'
LOG = 'asistente.avisos'
ADAPTADOR_FALSO = 'asistente.adaptadores.whatsapp.WhatsAppFalso'


@override_settings(WHATSAPP_ADAPTADOR=ADAPTADOR_FALSO)
class AvisoBase(panel.PanelBase):
    """Pedido por transferencia de $5.00 (total $5.75) del panel, con el canal de WhatsApp de la empresa."""

    def setUp(self):
        super().setUp()
        WhatsAppFalso.reiniciar()
        self.addCleanup(WhatsAppFalso.reiniciar)
        parche = mock.patch('asistente.avisos._dormir')
        self.dormir = parche.start()
        self.addCleanup(parche.stop)
        self.canal = CanalWhatsApp.objects.create(
            empresa=self.empresa, phone_number_id='1234567890', token=TOKEN, numero_dueno='+593 99 123 4567',
        )
        # 20:30 UTC es 15:30 en Guayaquil (UTC-5, sin horario de verano); el 5/12/2026 es sábado.
        Venta.objects.filter(pk=self.venta.pk).update(fecha_hora_entrega=datetime(2026, 12, 5, 20, 30, tzinfo=utc.utc))

    def confirmar(self, venta=None):
        """El dueño confirma el pago desde el panel; devuelve las acciones que quedaron para después del commit."""
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            respuesta = self.accion('confirmar_pago', venta)
        self.assertEqual(respuesta.status_code, 302)
        return callbacks

    def assertNadaEnviado(self):
        self.assertEqual(WhatsAppFalso.enviados, [])
        self.assertEqual(AvisoPedido.objects.count(), 0)


class AvisoEnviadoTests(AvisoBase):
    def test_confirmar_una_transferencia_envia_un_aviso_al_dueno_con_los_tres_datos(self):
        self.confirmar()
        self.assertEqual(self.estado(), 'pagado')
        self.assertEqual(len(WhatsAppFalso.enviados), 1)
        envio = WhatsAppFalso.enviados[0]
        self.assertEqual(envio['tipo'], 'template')
        self.assertEqual(envio['numero'], NUMERO_DUENO)
        self.assertEqual(envio['plantilla'], 'aviso_pedido_pagado')
        self.assertEqual(envio['idioma'], 'es')
        self.assertEqual(envio['empresa_id'], self.empresa.id)
        self.assertEqual(envio['parametros'], ['1 × Pan de yuca', '$5.75', 'sáb 05/12 15:30'])
        aviso = AvisoPedido.objects.get()
        self.assertEqual((aviso.empresa, aviso.venta), (self.empresa, self.venta))
        self.assertEqual(aviso.estado, 'enviado')
        self.assertEqual(aviso.intentos, 1)
        self.assertEqual(aviso.id_mensaje, envio['id'])
        self.assertEqual(aviso.error, '')

    def test_los_productos_se_agrupan_aunque_el_detalle_tenga_una_fila_por_unidad(self):
        otro = self.crear_producto(self.empresa, 'Torta', '2.50', stock=5)
        datos = self.datos(cantidad=2)
        datos[f'cantidad_{otro.id}'] = '1'
        self.assertEqual(self.enviar(datos).status_code, 201)
        venta = Venta.objects.latest('id')
        self.assertEqual(venta.detalles.count(), 3)
        self.assertEqual(self.subir(monto='14.38', venta=venta).status_code, 302)
        self.confirmar(venta)
        parametros = WhatsAppFalso.enviados[0]['parametros']
        self.assertEqual(parametros[0], '2 × Pan de yuca, 1 × Torta')
        self.assertEqual(parametros[1], f'${venta.total:.2f}')

    def test_una_lista_larga_de_productos_se_recorta_a_un_largo_seguro(self):
        for numero in range(40):
            producto = self.crear_producto(self.empresa, f'Producto con nombre bastante largo {numero}', '1.00')
            self.venta.detalles.create(producto=producto, precio_unitario=producto.precio)
        self.confirmar()
        productos = WhatsAppFalso.enviados[0]['parametros'][0]
        self.assertLessEqual(len(productos), 300)
        self.assertTrue(productos.startswith('1 × Pan de yuca'))
        self.assertTrue(productos.endswith('…'))

    def test_sin_hora_de_entrega_el_tercer_dato_es_sin_hora(self):
        Venta.objects.filter(pk=self.venta.pk).update(fecha_hora_entrega=None)
        self.confirmar()
        self.assertEqual(WhatsAppFalso.enviados[0]['parametros'][2], 'sin hora')

    def test_el_aviso_no_lleva_nombre_telefono_cedula_ni_direccion_del_cliente(self):
        Cliente.objects.filter(ventas=self.venta).update(ruc_cedula='1712345678', direccion='Calle Falsa 123')
        Venta.objects.filter(pk=self.venta.pk).update(direccion_entrega='Av. Secreta 45', telefono_contacto='0987654321')
        self.confirmar()
        envio = WhatsAppFalso.enviados[0]
        self.assertEqual(len(envio['parametros']), 3)
        texto = ' '.join(envio['parametros'])
        for dato in ('María', 'Pérez', '0991234567', '0987654321', '1712345678', 'Calle Falsa', 'Av. Secreta'):
            self.assertNotIn(dato, texto)


class SinAvisoTests(AvisoBase):
    """Solo el pase a `pagado` por confirmar el pago avisa; las demás acciones no."""

    def sin_aviso(self, accion, venta=None):
        # Tienda T5: confirmar puede dejar el envío de la factura por correo para después del commit;
        # lo que esta prueba cuida es que NO salga el aviso de WhatsApp al dueño.
        with mock.patch('ventas.factura_correo.enviar_factura_por_id'):
            with self.captureOnCommitCallbacks(execute=True):
                self.accion(accion, venta)
        self.assertNadaEnviado()

    def test_aceptar_efectivo_no_avisa(self):
        efectivo = self.pedido_efectivo()
        self.sin_aviso('aceptar_efectivo', efectivo)
        self.assertEqual(self.estado(efectivo), 'en_preparacion')

    def test_rechazar_el_pago_no_avisa(self):
        self.sin_aviso('rechazar_pago')
        self.assertEqual(self.estado(), 'pendiente_pago')

    def test_avanzar_no_avisa(self):
        self.confirmar()
        WhatsAppFalso.reiniciar()
        AvisoPedido.objects.all().delete()
        self.sin_aviso('avanzar')
        self.assertEqual(self.estado(), 'en_preparacion')

    def test_cancelar_no_avisa(self):
        self.sin_aviso('cancelar')
        self.assertEqual(self.estado(), 'anulada')

    def test_el_aviso_no_sale_si_la_confirmacion_se_revierte(self):
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with self.assertRaises(RuntimeError):
                with transaction.atomic():
                    aplicar_accion_pedido(
                        self.empresa, self.venta.pk, 'confirmar_pago', self.dueno,
                        **{k: v for k, v in self.datos_de_formulario().items()},
                    )
                    raise RuntimeError('algo falló después de confirmar')
        self.assertEqual(callbacks, [])
        self.assertNadaEnviado()
        self.assertEqual(self.estado(), 'pendiente_pago')


class FalloDelAvisoTests(AvisoBase):
    """S3: el pedido se confirma igual y el fallo del aviso queda registrado."""

    def assertFallido(self, intentos, texto):
        self.assertEqual(self.estado(), 'pagado')
        aviso = AvisoPedido.objects.get()
        self.assertEqual(aviso.estado, 'fallido')
        self.assertEqual(aviso.intentos, intentos)
        self.assertEqual(aviso.id_mensaje, '')
        self.assertIn(texto, aviso.error.lower())
        self.assertNotIn(TOKEN, aviso.error)
        return aviso

    def test_sin_canal_el_pedido_se_confirma_y_el_fallo_queda_registrado(self):
        self.canal.delete()
        with self.assertLogs(LOG, level='WARNING'):
            self.confirmar()
        self.assertNadaEnviado_pero_registrado()

    def assertNadaEnviado_pero_registrado(self):
        self.assertEqual(WhatsAppFalso.enviados, [])
        self.assertEqual(WhatsAppFalso.intentos, 0)
        aviso = self.assertFallido(0, 'sin canal')
        self.assertEqual((aviso.empresa, aviso.venta), (self.empresa, self.venta))

    def test_con_el_canal_inactivo_pasa_lo_mismo(self):
        CanalWhatsApp.objects.filter(pk=self.canal.pk).update(activo=False)
        with self.assertLogs(LOG, level='WARNING'):
            self.confirmar()
        self.assertNadaEnviado_pero_registrado()

    def test_un_error_temporal_dos_veces_y_luego_exito_envia_con_tres_intentos(self):
        WhatsAppFalso.fallar(ErrorTemporal('Servicio ocupado'), veces=2)
        self.confirmar()
        self.assertEqual(self.estado(), 'pagado')
        aviso = AvisoPedido.objects.get()
        self.assertEqual((aviso.estado, aviso.intentos), ('enviado', 3))
        self.assertEqual(aviso.id_mensaje, WhatsAppFalso.enviados[0]['id'])
        self.assertEqual(len(WhatsAppFalso.enviados), 1)
        self.assertEqual(self.dormir.call_count, 2)
        self.assertLessEqual(sum(c.args[0] for c in self.dormir.call_args_list), 5)

    def test_un_error_temporal_tres_veces_deja_el_aviso_fallido_con_tres_intentos(self):
        WhatsAppFalso.fallar(ErrorTemporal('Servicio ocupado'))
        with self.assertLogs(LOG, level='WARNING'):
            self.confirmar()
        aviso = self.assertFallido(3, 'servicio ocupado')
        self.assertEqual(WhatsAppFalso.intentos, 3)
        self.assertEqual(WhatsAppFalso.enviados, [])
        self.assertEqual(self.dormir.call_count, 2)
        self.assertEqual(aviso.estado, 'fallido')

    def test_un_error_permanente_no_se_reintenta(self):
        WhatsAppFalso.fallar(ErrorPermanente(f'WhatsApp rechazó el envío (HTTP 401) {TOKEN}'))
        with self.assertLogs(LOG, level='WARNING') as registro:
            self.confirmar()
        self.assertFallido(1, 'rechazó el envío')
        self.assertEqual(WhatsAppFalso.intentos, 1)
        self.dormir.assert_not_called()
        self.assertNotIn(TOKEN, '\n'.join(registro.output))

    def test_un_error_inesperado_del_adaptador_no_rompe_la_confirmacion_y_queda_registrado(self):
        WhatsAppFalso.fallar(RuntimeError(f'se cayó {TOKEN}'))
        with self.assertLogs(LOG, level='ERROR') as registro:
            self.confirmar()
        aviso = self.assertFallido(1, 'error inesperado')
        self.assertEqual(aviso.estado, 'fallido')
        self.assertEqual(self.venta.comprobantes.get().estado, 'aprobado')
        self.assertNotIn(TOKEN, '\n'.join(registro.output))

    def test_el_token_nunca_aparece_en_el_registro_de_un_envio_exitoso(self):
        with self.assertNoLogs(LOG, level='WARNING'):
            self.confirmar()
        self.assertNotIn(TOKEN, AvisoPedido.objects.get().error)


class PresupuestoDeTiempoTests(AvisoBase):
    """S3: el envío completo (intentos + pausas) cabe en 15 s aunque cada intento agote su tiempo límite."""

    def reloj_simulado(self, duracion_intento):
        """Reloj falso: cada intento fallido y cada pausa lo adelantan, sin esperar de verdad."""
        reloj = {'t': 1000.0}
        self.dormir.side_effect = lambda segundos: reloj.__setitem__('t', reloj['t'] + segundos)

        def intento_lento(*args, **kwargs):
            reloj['t'] += duracion_intento
            raise ErrorTemporal('WhatsApp no respondió a tiempo.')

        for parche in (
            mock.patch('asistente.avisos._reloj', side_effect=lambda: reloj['t']),
            mock.patch.object(WhatsAppFalso, 'enviar_plantilla', side_effect=intento_lento),
        ):
            parche.start()
            self.addCleanup(parche.stop)
        return reloj

    def test_con_errores_temporales_lentos_el_envio_total_no_pasa_de_15_segundos(self):
        reloj = self.reloj_simulado(duracion_intento=5)
        inicio = reloj['t']
        with self.assertLogs(LOG, level='WARNING'):
            self.confirmar()
        self.assertLessEqual(reloj['t'] - inicio, 15)
        self.assertEqual(self.estado(), 'pagado')
        aviso = AvisoPedido.objects.get()
        self.assertEqual(aviso.estado, 'fallido')
        self.assertGreaterEqual(aviso.intentos, 1)
        self.assertLess(aviso.intentos, 3)
        self.assertEqual(aviso.id_mensaje, '')
        self.assertIn('no se pudo enviar', aviso.error.lower())
        self.assertNotIn(TOKEN, aviso.error)

    def test_con_intentos_de_10_segundos_no_se_reintenta_pasado_el_presupuesto(self):
        reloj = self.reloj_simulado(duracion_intento=10)
        inicio = reloj['t']
        with self.assertLogs(LOG, level='WARNING'):
            self.confirmar()
        aviso = AvisoPedido.objects.get()
        self.assertEqual((aviso.estado, aviso.intentos), ('fallido', 1))
        self.assertLessEqual(reloj['t'] - inicio, 15)

    def test_con_fallos_rapidos_se_siguen_haciendo_los_tres_intentos(self):
        self.reloj_simulado(duracion_intento=0.1)
        with self.assertLogs(LOG, level='WARNING'):
            self.confirmar()
        aviso = AvisoPedido.objects.get()
        self.assertEqual((aviso.estado, aviso.intentos), ('fallido', 3))


class DobleConfirmacionTests(AvisoBase):
    def test_confirmar_dos_veces_solo_avisa_una_vez(self):
        datos_viejos = self.datos_de_formulario()  # el panel que el dueño tenía abierto antes de confirmar
        self.confirmar()
        with self.captureOnCommitCallbacks(execute=True):
            self.accion('confirmar_pago', datos=datos_viejos)
        self.assertEqual(self.estado(), 'pagado')
        self.assertEqual(len(WhatsAppFalso.enviados), 1)
        self.assertEqual(AvisoPedido.objects.count(), 1)

    def test_confirmar_dos_veces_con_el_panel_al_dia_solo_avisa_una_vez(self):
        self.confirmar()
        with self.captureOnCommitCallbacks(execute=True):
            self.accion('confirmar_pago')
        self.assertEqual(len(WhatsAppFalso.enviados), 1)
        self.assertEqual(AvisoPedido.objects.count(), 1)


class AislamientoTests(AvisoBase):
    """S6 (RS-01): el aviso siempre usa el canal de la empresa dueña del pedido."""

    def canal_de_otra_empresa(self):
        otra, _ = crear_empresa_con_dueno('rival')
        return CanalWhatsApp.objects.create(
            empresa=otra, phone_number_id='9999999999', token='tok-rival-456', numero_dueno='+593 98 000 1111',
        )

    def test_sin_canal_propio_nunca_se_usa_el_canal_de_otra_empresa(self):
        rival = self.canal_de_otra_empresa()
        self.canal.delete()
        self.confirmar()
        self.assertEqual(WhatsAppFalso.enviados, [])
        aviso = AvisoPedido.objects.get()
        self.assertEqual((aviso.estado, aviso.empresa), ('fallido', self.empresa))
        self.assertTrue(CanalWhatsApp.objects.filter(pk=rival.pk).exists())

    def test_con_dos_canales_el_aviso_va_al_numero_de_su_empresa(self):
        self.canal_de_otra_empresa()
        self.confirmar()
        self.assertEqual(len(WhatsAppFalso.enviados), 1)
        self.assertEqual(WhatsAppFalso.enviados[0]['empresa_id'], self.empresa.id)
        self.assertEqual(WhatsAppFalso.enviados[0]['numero'], NUMERO_DUENO)
        self.assertEqual(AvisoPedido.objects.get().empresa, self.empresa)


class AdminAvisoTests(AvisoBase):
    """El registro de avisos solo se consulta: no se crea, edita ni borra, y solo el superusuario lo ve."""

    def setUp(self):
        super().setUp()
        self.modelo_admin = AvisoPedidoAdmin(AvisoPedido, admin.site)

    def peticion(self, usuario):
        peticion = RequestFactory().get('/')
        peticion.user = usuario
        return peticion

    def test_esta_registrado_en_el_admin(self):
        self.assertIsInstance(admin.site._registry[AvisoPedido], AvisoPedidoAdmin)

    def test_el_superusuario_solo_puede_verlo(self):
        root = User.objects.create_superuser('root_falso', 'root@example.com', 'Clave-prueba-123')
        peticion = self.peticion(root)
        self.assertTrue(self.modelo_admin.has_module_permission(peticion))
        self.assertTrue(self.modelo_admin.has_view_permission(peticion))
        self.assertFalse(self.modelo_admin.has_add_permission(peticion))
        self.assertFalse(self.modelo_admin.has_change_permission(peticion))
        self.assertFalse(self.modelo_admin.has_delete_permission(peticion))

    def test_el_personal_que_no_es_superusuario_no_lo_ve(self):
        self.dueno.is_staff = True
        peticion = self.peticion(self.dueno)
        self.assertFalse(self.modelo_admin.has_module_permission(peticion))
        self.assertFalse(self.modelo_admin.has_view_permission(peticion))
