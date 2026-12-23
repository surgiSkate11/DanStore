"""P2 T2 (S1, S2, S3, S7): checkout de la tienda pública con la cuenta de la tienda ingresada.

Todo pasa por la vista pública `pedido_crear` (POST) y se mira la respuesta JSON y la base de datos.
Sin sesión el checkout sigue como antes (invitado): hay pruebas de que eso no cambió.
"""
import uuid
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from clientes.models import CuentaCliente, DireccionEntrega
from empresas.models import AjustesTienda, HorarioAtencion, ZonaEnvio
from productos.models import Producto

from .models import Venta
from .tests_checkout_tienda import CLAVE, Base as BaseTienda
from .tests_pedido_publico import MISMO_DIA


def datos_minimos(base, **extra):
    """Lo que manda el checkout con sesión: solo el carrito, la entrega y el pago (sin nombre ni teléfono)."""
    datos = {f'cantidad_{base.pan.pk}': '2', 'tipo_entrega': 'retiro', 'metodo_pago': 'transferencia'}
    datos.update(extra)
    return datos


class SesionBase(BaseTienda):
    def setUp(self):
        super().setUp()
        self.ingresar()

    def pedir_sesion(self, **extra):
        return self.client.post(self.url, datos_minimos(self, **extra))

    def errores(self, respuesta, status=400):
        self.assertEqual(respuesta.status_code, status, respuesta.content[:300])
        cuerpo = respuesta.json()
        self.assertFalse(cuerpo['ok'])
        return cuerpo['errores']

    def assertNingunPedido(self):
        self.assertFalse(Venta.objects.exists())

    def direccion(self, cuenta=None, zona='propia', **extra):
        datos = dict(alias='Casa', direccion='Av. Siempre Viva 123', referencia='Portón verde',
                     zona=self.zona if zona == 'propia' else zona)
        datos.update(extra)
        return DireccionEntrega.objects.create(cuenta=cuenta or self.cuenta, **datos)


# ── S1: sin nombre ni teléfono ───────────────────────────────────────────────────────────────────────
class DatosDeLaCuentaTests(SesionBase):
    def test_con_sesion_no_se_piden_nombre_ni_telefono_y_se_usan_los_de_la_cuenta(self):
        respuesta = self.pedir_sesion()
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get()
        self.assertEqual((venta.nombre_cliente, venta.telefono_contacto), ('Ana Pérez', '0991234567'))
        self.assertEqual(venta.cuenta_cliente, self.cuenta)

    def test_la_respuesta_trae_numero_url_y_estado_sin_whatsapp_ni_guardar_url(self):
        cuerpo = self.pedir_sesion().json()
        self.assertEqual(sorted(cuerpo), ['estado', 'numero', 'ok', 'url'])
        self.assertEqual(cuerpo['numero'], Venta.objects.get().numero_factura)

    def test_si_llegan_otro_nombre_y_telefono_se_ignoran_y_vale_el_de_la_cuenta(self):
        self.assertEqual(self.pedir_sesion(nombre='Intruso', telefono='0000000').status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual((venta.nombre_cliente, venta.telefono_contacto), ('Ana Pérez', '0991234567'))

    def test_una_cuenta_sin_telefono_debe_darlo_y_sin_el_no_se_crea_el_pedido(self):
        CuentaCliente.objects.filter(pk=self.cuenta.pk).update(telefono='')
        self.assertEqual(self.errores(self.pedir_sesion())['telefono'], ['Escribe tu teléfono.'])
        self.assertNingunPedido()
        self.assertEqual(self.pedir_sesion(telefono='0987654321').status_code, 201)
        self.assertEqual(Venta.objects.get().telefono_contacto, '0987654321')

    def test_el_mismo_envio_repetido_con_sesion_devuelve_el_mismo_pedido(self):
        clave = str(uuid.uuid4())
        primero = self.pedir_sesion(clave_envio=clave)
        segundo = self.pedir_sesion(clave_envio=clave)
        self.assertEqual((primero.status_code, segundo.status_code), (201, 200))
        self.assertEqual(primero.json()['numero'], segundo.json()['numero'])
        self.assertEqual(Venta.objects.count(), 1)

    def test_la_pagina_con_sesion_no_pide_nombre_ni_telefono_y_sin_sesion_si(self):
        url = reverse('tienda_publica', args=[self.empresa.slug])
        con_sesion = self.client.get(url)
        self.assertNotContains(con_sesion, 'id="pedNombre"')
        self.assertNotContains(con_sesion, 'id="pedTelefono"')
        self.client.post(reverse('tienda_salir', args=[self.empresa.slug]))
        invitado = self.client.get(url)
        self.assertContains(invitado, 'id="pedNombre"')
        self.assertContains(invitado, 'id="pedTelefono"')


class InvitadoSigueIgualTests(BaseTienda):
    """Sin sesión nada cambia: nombre, teléfono y fecha siguen siendo obligatorios y se ofrece «Guardar mis datos»."""

    def setUp(self):
        super().setUp()
        AjustesTienda.objects.update_or_create(empresa=self.empresa, defaults={'exige_cuenta': False})

    def test_el_invitado_sin_nombre_ni_telefono_es_rechazado_igual_que_antes(self):
        respuesta = self.client.post(self.url, datos_minimos(self, fecha_hora_entrega=MISMO_DIA))
        self.assertEqual(respuesta.status_code, 400)
        errores = respuesta.json()['errores']
        self.assertEqual((errores['nombre'], errores['telefono']), (['Escribe tu nombre.'], ['Escribe tu teléfono.']))
        self.assertNingunPedido()

    def test_el_invitado_sigue_obligado_a_elegir_la_fecha_aunque_mande_entrega_ahora(self):
        respuesta = self.pedir(fecha_hora_entrega='', entrega_cuando='ahora')
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(respuesta.json()['errores']['fecha_hora_entrega'], ['Elige la fecha y hora de entrega.'])
        self.assertNingunPedido()

    def test_el_invitado_recibe_guardar_url_y_su_pedido_guarda_la_fecha_elegida(self):
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 201)
        self.assertIn('guardar_url', respuesta.json())
        venta = Venta.objects.get()
        self.assertIsNone(venta.cuenta_cliente)
        self.assertFalse(venta.entrega_lo_antes_posible)
        self.assertIsNotNone(venta.fecha_hora_entrega)

    def test_el_invitado_no_puede_usar_una_direccion_guardada(self):
        direccion = self.cuenta.direcciones.create(alias='Casa', direccion='Av. 1', zona=self.zona)
        respuesta = self.pedir(tipo_entrega='domicilio', direccion_id=str(direccion.pk), zona='')
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(respuesta.json()['errores']['direccion_entrega'],
                         ['La dirección es obligatoria para la entrega a domicilio.'])
        self.assertNingunPedido()

    def assertNingunPedido(self):
        self.assertFalse(Venta.objects.exists())


# ── S2: direcciones guardadas ────────────────────────────────────────────────────────────────────────
class DireccionGuardadaTests(SesionBase):
    def test_elegir_una_direccion_guardada_copia_direccion_referencia_zona_y_tarifa_al_pedido(self):
        guardada = self.direccion()
        respuesta = self.pedir_sesion(tipo_entrega='domicilio', direccion_id=str(guardada.pk))
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        venta = Venta.objects.get()
        self.assertEqual(venta.direccion_entrega, 'Av. Siempre Viva 123\nReferencia: Portón verde')
        self.assertEqual((venta.zona_envio, venta.envio), (self.zona, Decimal('2.50')))
        self.assertEqual(venta.total, venta.subtotal + venta.iva + Decimal('2.50'))

    def test_las_coordenadas_de_la_direccion_viajan_en_el_pedido(self):
        guardada = self.direccion(latitud=Decimal('-2.170998'), longitud=Decimal('-79.922359'))
        self.assertEqual(self.pedir_sesion(tipo_entrega='domicilio', direccion_id=str(guardada.pk)).status_code, 201)
        self.assertEqual(Venta.objects.get().direccion_entrega,
                         'Av. Siempre Viva 123\nReferencia: Portón verde\nUbicación: -2.170998, -79.922359')

    def test_la_direccion_de_otra_cuenta_de_la_misma_tienda_se_rechaza_sin_crear_pedido(self):
        otra_cuenta = crear_cuenta(self.empresa, 'Luis Mora', '0990000001', 'luis@example.com', CLAVE)
        ajena = self.direccion(cuenta=otra_cuenta, direccion='Calle de Luis')
        errores = self.errores(self.pedir_sesion(tipo_entrega='domicilio', direccion_id=str(ajena.pk)))
        self.assertEqual(errores['direccion_id'], ['Elige una de tus direcciones guardadas o escribe una nueva.'])
        self.assertNingunPedido()

    def test_la_direccion_de_otra_tienda_se_rechaza_sin_crear_pedido(self):
        cuenta_otra = crear_cuenta(self.otra, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE)
        zona_otra = ZonaEnvio.objects.create(empresa=self.otra, nombre='Norte', costo=Decimal('1'))
        ajena = DireccionEntrega.objects.create(cuenta=cuenta_otra, alias='Casa', direccion='Calle ajena',
                                                zona=zona_otra)
        errores = self.errores(self.pedir_sesion(tipo_entrega='domicilio', direccion_id=str(ajena.pk)))
        self.assertEqual(errores['direccion_id'], ['Elige una de tus direcciones guardadas o escribe una nueva.'])
        self.assertNingunPedido()

    def test_un_id_que_no_es_un_numero_o_no_existe_se_rechaza_sin_500(self):
        for valor in ('abc', '²', '9' * 5000, '999999'):
            with self.subTest(valor=valor[:6]):
                errores = self.errores(self.pedir_sesion(tipo_entrega='domicilio', direccion_id=valor))
                self.assertIn('direccion_id', errores)
        self.assertNingunPedido()

    def test_una_direccion_cuya_zona_ya_no_esta_activa_se_rechaza_con_su_mensaje(self):
        guardada = self.direccion()
        ZonaEnvio.objects.filter(pk=self.zona.pk).update(activa=False)
        errores = self.errores(self.pedir_sesion(tipo_entrega='domicilio', direccion_id=str(guardada.pk)))
        self.assertEqual(errores['direccion_id'], ['La zona de esa dirección ya no está disponible. '
                                                   'Edítala en «Mis direcciones» o elige otra.'])
        self.assertNingunPedido()

    def test_con_retiro_la_direccion_elegida_se_ignora(self):
        guardada = self.direccion()
        self.assertEqual(self.pedir_sesion(direccion_id=str(guardada.pk)).status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual((venta.direccion_entrega, venta.zona_envio, venta.envio), ('', None, Decimal('0')))

    def test_la_pagina_con_sesion_ofrece_las_direcciones_con_la_predeterminada_elegida(self):
        self.direccion(alias='Casa')
        self.direccion(alias='Oficina', direccion='Calle del trabajo', predeterminada=True)
        pagina = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertContains(pagina, 'id="pedDirSel"')
        self.assertContains(pagina, 'Oficina')
        html = pagina.content.decode()
        opcion = html[html.index('Oficina'):]
        self.assertIn('selected', html[html.rindex('<option', 0, html.index('Oficina')):html.index('Oficina')])
        self.assertIn('Agregar otra dirección', opcion)


class DireccionNuevaTests(SesionBase):
    def nueva(self, **extra):
        datos = dict(tipo_entrega='domicilio', direccion_entrega='Av. Nueva 45', zona=str(self.zona.pk),
                     referencia='Frente al parque')
        datos.update(extra)
        return self.pedir_sesion(**datos)

    def test_una_direccion_nueva_va_al_pedido_y_por_defecto_no_se_guarda_en_la_cuenta(self):
        self.assertEqual(self.nueva().status_code, 201)
        venta = Venta.objects.get()
        self.assertEqual(venta.direccion_entrega, 'Av. Nueva 45\nReferencia: Frente al parque')
        self.assertEqual((venta.zona_envio, venta.envio), (self.zona, Decimal('2.50')))
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_con_guardar_se_guarda_en_la_cuenta_con_sus_datos_y_queda_predeterminada_si_es_la_primera(self):
        respuesta = self.nueva(guardar_direccion='1', alias='Casa', latitud='-2.170998', longitud='-79.922359')
        self.assertEqual(respuesta.status_code, 201, respuesta.content[:300])
        guardada = DireccionEntrega.objects.get()
        self.assertEqual((guardada.cuenta, guardada.alias, guardada.direccion, guardada.zona, guardada.referencia),
                         (self.cuenta, 'Casa', 'Av. Nueva 45', self.zona, 'Frente al parque'))
        self.assertEqual((guardada.latitud, guardada.longitud), (Decimal('-2.170998'), Decimal('-79.922359')))
        self.assertTrue(guardada.predeterminada)
        self.assertIn('Ubicación: -2.170998, -79.922359', Venta.objects.get().direccion_entrega)

    def test_guardar_sin_nombre_para_la_direccion_se_rechaza_y_no_crea_el_pedido(self):
        errores = self.errores(self.nueva(guardar_direccion='1'))
        self.assertEqual(errores['alias'], ['Ponle un nombre a la dirección (por ejemplo: Casa).'])
        self.assertNingunPedido()
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_sin_direccion_ni_zona_se_rechaza_con_los_mensajes_de_siempre(self):
        errores = self.errores(self.pedir_sesion(tipo_entrega='domicilio'))
        self.assertEqual(errores['direccion_entrega'], ['Escribe la dirección de entrega.'])
        self.assertEqual(errores['zona'], ['Elige tu zona de entrega.'])
        self.assertNingunPedido()

    def test_una_zona_ajena_pausada_o_rara_se_rechaza_sin_500(self):
        pausada = ZonaEnvio.objects.create(empresa=self.empresa, nombre='Lejos', costo=Decimal('9'), activa=False)
        ajena = ZonaEnvio.objects.create(empresa=self.otra, nombre='Ajena', costo=Decimal('0'))
        for zona in ('', str(pausada.pk), str(ajena.pk), 'abc', '²', '9' * 5000):
            with self.subTest(zona=zona[:5]):
                self.assertEqual(self.errores(self.nueva(zona=zona))['zona'], ['Elige tu zona de entrega.'])
        self.assertNingunPedido()

    def test_coordenadas_invalidas_o_a_medias_se_rechazan(self):
        casos = [({'latitud': '95', 'longitud': '10'}, 'latitud'), ({'latitud': '10'}, '__all__')]
        for extra, campo in casos:
            with self.subTest(extra=extra):
                self.assertIn(campo, self.errores(self.nueva(**extra)))
        self.assertNingunPedido()

    def test_con_el_maximo_de_direcciones_guardar_otra_se_rechaza_sin_crear_pedido(self):
        for n in range(DireccionEntrega.MAXIMO_POR_CUENTA):
            self.direccion(alias=f'D{n}')
        errores = self.errores(self.nueva(guardar_direccion='1', alias='Una más'))
        self.assertEqual(errores['guardar_direccion'], [
            f'Ya guardaste el máximo de {DireccionEntrega.MAXIMO_POR_CUENTA} direcciones. Borra una para agregar otra.'])
        self.assertNingunPedido()
        self.assertEqual(self.nueva().status_code, 201)  # sin guardar sí puede pedir

    def test_si_el_pedido_se_rechaza_la_direccion_no_se_guarda(self):
        datos = dict(tipo_entrega='domicilio', direccion_entrega='Av. Nueva 45', zona=str(self.zona.pk),
                     guardar_direccion='1', alias='Casa')
        respuesta = self.client.post(self.url, datos)  # sin carrito
        self.assertEqual(respuesta.status_code, 400)
        self.assertNingunPedido()
        self.assertFalse(DireccionEntrega.objects.exists())

    def test_el_mismo_envio_repetido_no_guarda_la_direccion_dos_veces(self):
        clave = str(uuid.uuid4())
        self.nueva(guardar_direccion='1', alias='Casa', clave_envio=clave)
        self.nueva(guardar_direccion='1', alias='Casa', clave_envio=clave)
        self.assertEqual((Venta.objects.count(), DireccionEntrega.objects.count()), (1, 1))

    def test_el_formulario_de_siempre_con_direccion_y_zona_sigue_funcionando_con_sesion(self):
        respuesta = self.pedir(tipo_entrega='domicilio', direccion_entrega='Av. 1 y Calle 2', zona=str(self.zona.pk))
        self.assertEqual(respuesta.status_code, 201)
        self.assertEqual(Venta.objects.get().direccion_entrega, 'Av. 1 y Calle 2')


# ── S3: «Lo antes posible» o programar ───────────────────────────────────────────────────────────────
class EntregaProgramadaTests(SesionBase):
    def test_por_defecto_es_lo_antes_posible_y_no_guarda_fecha(self):
        self.assertEqual(self.pedir_sesion().status_code, 201)
        venta = Venta.objects.get()
        self.assertTrue(venta.entrega_lo_antes_posible)
        self.assertIsNone(venta.fecha_hora_entrega)

    def test_entrega_ahora_ignora_una_fecha_que_llegue(self):
        self.assertEqual(self.pedir_sesion(entrega_cuando='ahora', fecha_hora_entrega=MISMO_DIA).status_code, 201)
        venta = Venta.objects.get()
        self.assertTrue(venta.entrega_lo_antes_posible)
        self.assertIsNone(venta.fecha_hora_entrega)

    def test_programada_guarda_la_fecha_y_hora_y_no_es_lo_antes_posible(self):
        self.assertEqual(self.pedir_sesion(entrega_cuando='programada', fecha_hora_entrega=MISMO_DIA).status_code, 201)
        venta = Venta.objects.get()
        self.assertFalse(venta.entrega_lo_antes_posible)
        self.assertEqual(timezone.localtime(venta.fecha_hora_entrega).strftime('%Y-%m-%d %H:%M'), '2026-11-23 15:00')

    def test_programada_sin_fecha_se_rechaza(self):
        errores = self.errores(self.pedir_sesion(entrega_cuando='programada'))
        self.assertEqual(errores['fecha_hora_entrega'], ['Elige la fecha y hora de entrega.'])
        self.assertNingunPedido()

    def test_programada_en_el_pasado_se_rechaza(self):
        errores = self.errores(self.pedir_sesion(entrega_cuando='programada', fecha_hora_entrega='2026-11-23T09:00'))
        self.assertEqual(errores['fecha_hora_entrega'], ['La fecha y hora de entrega ya pasó.'])
        self.assertNingunPedido()

    def test_programada_con_demasiada_anticipacion_se_rechaza_y_el_ultimo_dia_permitido_se_acepta(self):
        errores = self.errores(self.pedir_sesion(entrega_cuando='programada', fecha_hora_entrega='2026-12-08T15:00'))
        self.assertEqual(errores['fecha_hora_entrega'],
                         ['Solo puedes programar la entrega con hasta 14 días de anticipación.'])
        self.assertNingunPedido()
        self.assertEqual(self.pedir_sesion(entrega_cuando='programada',
                                           fecha_hora_entrega='2026-12-07T15:00').status_code, 201)

    def test_programada_fuera_del_horario_se_rechaza_con_el_mensaje_del_horario(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=1).update(abierto=False, apertura=None,
                                                                                  cierre=None)
        errores = self.errores(self.pedir_sesion(entrega_cuando='programada', fecha_hora_entrega='2026-11-24T15:00'))
        self.assertEqual(errores['fecha_hora_entrega'], ['El negocio está cerrado los martes.'])
        self.assertNingunPedido()

    def test_una_fecha_con_formato_raro_se_rechaza(self):
        errores = self.errores(self.pedir_sesion(entrega_cuando='programada', fecha_hora_entrega='mañana'))
        self.assertEqual(errores['fecha_hora_entrega'], ['La fecha y hora de entrega no es válida.'])
        self.assertNingunPedido()

    def test_lo_antes_posible_con_el_negocio_cerrado_ahora_se_rechaza_y_sugiere_programar(self):
        HorarioAtencion.semana(self.empresa)
        HorarioAtencion.objects.filter(empresa=self.empresa, dia_semana=0).update(abierto=False, apertura=None,
                                                                                  cierre=None)
        errores = self.errores(self.pedir_sesion())
        self.assertEqual(errores['fecha_hora_entrega'],
                         ['El negocio está cerrado ahora. Programa tu entrega para cuando abra.'])
        self.assertNingunPedido()

    def test_un_valor_desconocido_de_entrega_cuando_se_rechaza(self):
        errores = self.errores(self.pedir_sesion(entrega_cuando='manana'))
        self.assertEqual(errores['entrega_cuando'], ['Elige «Lo antes posible» o programa tu entrega.'])
        self.assertNingunPedido()

    def test_sin_entrega_cuando_pero_con_fecha_se_toma_como_programada(self):
        self.assertEqual(self.pedir_sesion(fecha_hora_entrega=MISMO_DIA).status_code, 201)
        venta = Venta.objects.get()
        self.assertFalse(venta.entrega_lo_antes_posible)
        self.assertIsNotNone(venta.fecha_hora_entrega)

    def test_el_dueno_ve_lo_antes_posible_en_el_panel_y_el_cliente_en_el_seguimiento(self):
        self.pedir_sesion()
        venta = Venta.objects.get()
        seguimiento = self.client.get(reverse('pedido_publico', args=[self.empresa.slug, venta.token]))
        self.assertContains(seguimiento, 'Lo antes posible')
        self.client.post(reverse('tienda_salir', args=[self.empresa.slug]))
        self.client.force_login(self.dueno)
        self.assertContains(self.client.get(reverse('panel_pedidos')), 'Lo antes posible')

    def test_el_dueno_y_el_cliente_ven_la_fecha_programada(self):
        self.pedir_sesion(entrega_cuando='programada', fecha_hora_entrega=MISMO_DIA)
        venta = Venta.objects.get()
        seguimiento = self.client.get(reverse('pedido_publico', args=[self.empresa.slug, venta.token]))
        self.assertContains(seguimiento, '23/11/2026 15:00')
        self.assertNotContains(seguimiento, 'Lo antes posible')
        self.client.post(reverse('tienda_salir', args=[self.empresa.slug]))
        self.client.force_login(self.dueno)
        panel = self.client.get(reverse('panel_pedidos'))
        self.assertContains(panel, '23/11/2026 15:00')
        self.assertNotContains(panel, 'Lo antes posible')

    def test_la_pagina_con_sesion_ofrece_lo_antes_posible_por_defecto_y_programar(self):
        pagina = self.client.get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertContains(pagina, 'Lo antes posible')
        self.assertContains(pagina, 'name="entrega_cuando"')
        self.assertContains(pagina, 'id="pedEntregaFecha"')
        self.assertContains(pagina, 'id="pedEntregaHora"')


class SesionNoRompeOtrasReglasTests(SesionBase):
    def test_un_carrito_vacio_con_sesion_se_rechaza_y_no_cambia_el_stock(self):
        respuesta = self.client.post(self.url, {'tipo_entrega': 'retiro', 'metodo_pago': 'transferencia'})
        self.assertEqual(respuesta.status_code, 400)
        self.assertNingunPedido()
        self.assertEqual(Producto.objects.get(pk=self.pan.pk).stock, 10)

    def test_efectivo_con_domicilio_sigue_rechazado_con_sesion(self):
        guardada = self.direccion()
        respuesta = self.pedir_sesion(tipo_entrega='domicilio', direccion_id=str(guardada.pk), metodo_pago='efectivo')
        self.assertEqual(respuesta.status_code, 400)
        self.assertNingunPedido()
