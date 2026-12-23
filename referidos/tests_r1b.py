"""Referidos R1b (S5, S6, S7, S8, S12): códigos, alta del referido, antifraude y emisión idempotente de premios.

Aquí se prueba el servicio (`referidos.servicio`); los ganchos de eventos y las pantallas tienen sus propios archivos.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone

from clientes.cuentas import ALFABETO_CODIGO, crear_cuenta
from clientes.models import CuentaCliente
from cupones.models import Cupon
from empresas.testing import crear_empresa_con_dueno
from productos.models import Producto
from ventas.models import RegistroAuditoria

from . import servicio
from .configuracion import cambiar_estado, guardar_configuracion
from .models import Referido

CLAVE = 'Clave-segura-123'


def cedula_valida(base):
    """Completa 9 dígitos con el verificador: el alta en caja valida la cédula (Compra robusta T2)."""
    from clientes.validadores import es_cedula_valida
    return next(base + str(d) for d in range(10) if es_cedula_valida(base + str(d)))


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])  # pruebas más rápidas
class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('r1b-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('r1b-b')
        self.camiseta = Producto.objects.create(empresa=self.empresa, nombre='Camiseta', precio=Decimal('10'),
                                                stock=50, estado='disponible')
        self.contador = 0
        self.referidor = self.cuenta('Rita Referidora')

    def cuenta(self, nombre='Persona', empresa=None):
        self.contador += 1
        return crear_cuenta(empresa or self.empresa, nombre, f'09911{self.contador:05d}',
                            f'persona{self.contador}-{(empresa or self.empresa).slug}@example.com', CLAVE,
                            cedula=cedula_valida(f'01{self.contador:07d}'))

    def nivel(self, **extra):
        datos = dict(nombre='Plata', evento='verificacion', cantidad=2, tipo_premio='productos', valor='',
                     vigencia_dias=30, repetible=False, limite_mes=0, productos=[(self.camiseta.pk, 1)])
        datos.update(extra)
        return datos

    def programa(self, *niveles, activar=True, empresa=None, **parametros):
        empresa = empresa or self.empresa
        parametros = {'referidos_por_dia': 50, **parametros}
        guardar_configuracion(empresa, list(niveles) or [self.nivel()], parametros=parametros)
        if activar:
            cambiar_estado(empresa, 'activar')

    def referir(self, referidor=None, verificado_hace_dias=None, compra=False, **extra):
        """Un referido válido del referidor; opcionalmente ya verificado hace N días o con su primera compra."""
        referidor = referidor or self.referidor
        cuenta = self.cuenta('Referido', empresa=referidor.empresa)
        referido = servicio.registrar_referido(referidor.empresa, referidor, cuenta, 'invitacion', **extra)
        cambios = {}
        if verificado_hace_dias is not None:
            cambios['verificado_en'] = timezone.now() - timedelta(days=verificado_hace_dias)
        if compra:
            cambios['primera_compra_en'] = timezone.now()
        Referido.objects.filter(pk=referido.pk).update(**cambios)
        if compra:
            from ventas.models import Venta
            from clientes.models import Cliente
            cliente = Cliente.objects.create(nombre='Cliente', ruc_cedula=cuenta.cedula)
            venta = Venta.objects.create(empresa=referidor.empresa, cliente=cliente, estado='completada')
            Referido.objects.filter(pk=referido.pk).update(primera_compra_venta=venta)
        return Referido.objects.get(pk=referido.pk)

    def cupones(self, referidor=None):
        return Cupon.objects.filter(cuenta=referidor or self.referidor, origen='referido')

    def auditoria(self, accion):
        return RegistroAuditoria.objects.filter(accion=accion)


class CodigoTests(Base):
    def test_el_codigo_tiene_8_caracteres_del_alfabeto_y_no_cambia(self):
        codigo = servicio.codigo_de(self.referidor)
        self.assertEqual(len(codigo), 8)
        self.assertTrue(set(codigo) <= set(ALFABETO_CODIGO))
        self.assertEqual(servicio.codigo_de(self.referidor), codigo)
        self.assertEqual(CuentaCliente.objects.get(pk=self.referidor.pk).codigo_referido, codigo)

    def test_cada_cuenta_tiene_su_codigo(self):
        otra = self.cuenta()
        self.assertNotEqual(servicio.codigo_de(self.referidor), servicio.codigo_de(otra))

    def test_el_codigo_se_resuelve_solo_dentro_de_su_empresa(self):
        codigo = servicio.codigo_de(self.referidor)
        self.assertEqual(servicio.cuenta_por_codigo(self.empresa, codigo), self.referidor)
        self.assertIsNone(servicio.cuenta_por_codigo(self.otra, codigo))

    def test_acepta_minusculas_espacios_y_guion_y_rechaza_basura(self):
        codigo = servicio.codigo_de(self.referidor)
        escrito = f' {codigo[:4].lower()}-{codigo[4:].lower()} '
        self.assertEqual(servicio.cuenta_por_codigo(self.empresa, escrito), self.referidor)
        for basura in ['', None, '   ', 'ñññ', '00000000', 'A' * 500, '\x00\x01', "' OR 1=1 --", codigo[:7]]:
            self.assertIsNone(servicio.cuenta_por_codigo(self.empresa, basura), basura)

    def test_una_cuenta_desactivada_no_resuelve(self):
        codigo = servicio.codigo_de(self.referidor)
        CuentaCliente.objects.filter(pk=self.referidor.pk).update(activa=False)
        self.assertIsNone(servicio.cuenta_por_codigo(self.empresa, codigo))

    def test_el_programa_solo_esta_activo_cuando_el_dueno_lo_activa(self):
        self.assertIsNone(servicio.programa_activo(self.empresa))
        self.programa(activar=False)
        self.assertIsNone(servicio.programa_activo(self.empresa))
        cambiar_estado(self.empresa, 'activar')
        self.assertEqual(servicio.programa_activo(self.empresa).empresa, self.empresa)
        self.assertIsNone(servicio.programa_activo(self.otra))


class AltaDelReferidoTests(Base):
    def setUp(self):
        super().setUp()
        self.programa(referidos_por_dia=2)

    def test_registra_un_referido_valido_con_su_auditoria_sin_datos_personales(self):
        cuenta = self.cuenta()
        referido = servicio.registrar_referido(self.empresa, self.referidor, cuenta, 'invitacion', huella='h' * 64)
        self.assertEqual((referido.estado, referido.origen, referido.empresa, referido.referidor, referido.referido),
                         ('valido', 'invitacion', self.empresa, self.referidor, cuenta))
        self.assertIsNone(referido.verificado_en)
        self.assertIsNone(referido.primera_compra_venta)
        registro = self.auditoria('referido_registrado').get()
        self.assertEqual(registro.empresa, self.empresa)
        self.assertNotIn(cuenta.cedula, str(registro.datos) + registro.descripcion)
        self.assertNotIn(cuenta.email, str(registro.datos) + registro.descripcion)

    def test_un_auto_referido_se_rechaza_y_no_guarda_nada(self):
        with self.assertRaises(servicio.RegistroRechazado) as contexto:
            servicio.registrar_referido(self.empresa, self.referidor, self.referidor, 'invitacion')
        self.assertEqual(str(contexto.exception), 'No puedes referirte a ti mismo.')
        self.assertEqual(Referido.objects.count(), 0)
        self.assertEqual(self.auditoria('referido_registrado').count(), 0)

    def test_un_referido_no_cambia_de_referidor(self):
        cuenta = self.cuenta()
        servicio.registrar_referido(self.empresa, self.referidor, cuenta, 'invitacion')
        otro = self.cuenta('Otro referidor')
        with self.assertRaises(servicio.RegistroRechazado) as contexto:
            servicio.registrar_referido(self.empresa, otro, cuenta, 'caja')
        self.assertEqual(str(contexto.exception),
                         'Esta persona ya fue referida por otro cliente: no se puede cambiar.')
        self.assertEqual(Referido.objects.get(referido=cuenta).referidor, self.referidor)
        self.assertEqual(Referido.objects.count(), 1)

    def test_no_mezcla_empresas(self):
        ajena = self.cuenta(empresa=self.otra)
        with self.assertRaises(servicio.RegistroRechazado):
            servicio.registrar_referido(self.empresa, self.referidor, ajena, 'invitacion')
        with self.assertRaises(servicio.RegistroRechazado):
            servicio.registrar_referido(self.otra, self.referidor, ajena, 'invitacion')
        self.assertEqual(Referido.objects.count(), 0)

    def test_pasarse_de_referidos_por_dia_deja_el_referido_en_revision(self):
        primero = self.referir()
        segundo = self.referir()
        tercero = self.referir()
        self.assertEqual([primero.estado, segundo.estado, tercero.estado], ['valido', 'valido', 'en_revision'])
        self.assertEqual(tercero.motivo, 'Superó el límite de referidos por día.')

    def test_los_de_hace_mas_de_24_horas_no_cuentan_para_el_limite_diario(self):
        for _ in range(2):
            referido = self.referir()
            Referido.objects.filter(pk=referido.pk).update(creado_en=timezone.now() - timedelta(hours=25))
        self.assertEqual(self.referir().estado, 'valido')

    def test_el_limite_diario_es_por_referidor(self):
        otro = self.cuenta('Otro')
        for _ in range(3):
            self.referir(otro)
        self.assertEqual(self.referir().estado, 'valido')

    def test_la_misma_huella_que_el_referidor_deja_el_referido_en_revision(self):
        self.programa(activar=False, referidos_por_dia=10)
        CuentaCliente.objects.filter(pk=self.referidor.pk).update(huella_dispositivo='a' * 64)
        referidor = CuentaCliente.objects.get(pk=self.referidor.pk)
        igual = self.referir(referidor, huella='a' * 64)
        distinta = self.referir(referidor, huella='b' * 64)
        sin_huella = self.referir(referidor, huella='')
        self.assertEqual((igual.estado, igual.motivo), ('en_revision', 'Mismo dispositivo que el referidor.'))
        self.assertEqual((distinta.estado, sin_huella.estado), ('valido', 'valido'))

    def test_un_referido_en_revision_deja_su_auditoria(self):
        self.referir(), self.referir(), self.referir()
        self.assertEqual(self.auditoria('referido_registrado').count(), 3)
        self.assertEqual(self.auditoria('referido_registrado').latest('pk').datos['estado'], 'en_revision')


class EmisionTests(Base):
    def test_emite_un_cupon_con_la_copia_de_las_reglas_al_cumplir_el_nivel(self):
        self.programa(self.nivel(nombre='Plata', cantidad=2, vigencia_dias=15), dias_liberacion=2)
        self.referir(verificado_hace_dias=3)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.referir(verificado_hace_dias=3)
        emitidos = servicio.evaluar(self.referidor)
        self.assertEqual(len(emitidos), 1)
        cupon = self.cupones().get()
        self.assertEqual(emitidos[0], cupon)
        self.assertEqual((cupon.empresa, cupon.tipo, cupon.estado), (self.empresa, 'productos', 'disponible'))
        self.assertEqual(cupon.origen_id, f'referido:{self.referidor.pk}:verificacion:2:1')
        self.assertEqual([(p.nombre, p.cantidad) for p in cupon.productos.all()], [('Camiseta', 1)])
        self.assertAlmostEqual((cupon.vence_en - timezone.now()).total_seconds(), 15 * 86400, delta=60)
        self.assertIn('Plata', cupon.descripcion)
        nivel = cupon.reglas['nivel']
        self.assertEqual((nivel['orden'], nivel['nombre'], nivel['evento'], nivel['cantidad'], nivel['tipo_premio'],
                          nivel['vigencia_dias'], nivel['repetible'], nivel['limite_mes']),
                         (1, 'Plata', 'verificacion', 2, 'productos', 15, False, 0))
        self.assertEqual(nivel['productos'], [{'producto_id': self.camiseta.pk, 'nombre': 'Camiseta', 'cantidad': 1,
                                               'precio': '10.00'}])  # R3: el precio de venta al ganar sirve para el costo
        self.assertEqual((cupon.reglas['programa']['dias_liberacion'], cupon.reglas['programa']['premios_por_mes']),
                         (2, 50))
        self.assertEqual(self.auditoria('referido_premio').get().objeto_id, cupon.pk)

    def test_la_verificacion_espera_los_dias_de_liberacion(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=2)
        self.referir(verificado_hace_dias=1)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().count(), 0)

    def test_sin_dias_de_liberacion_cuenta_de_inmediato(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=0)
        self.assertEqual(len(servicio.evaluar(self.referidor)), 1)

    def test_un_referido_sin_verificar_no_cuenta(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir()
        self.assertEqual(servicio.evaluar(self.referidor), [])

    def test_evaluar_dos_veces_no_duplica(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        self.assertEqual(len(servicio.evaluar(self.referidor)), 1)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        servicio.evaluar(self.referidor)
        self.assertEqual(self.cupones().count(), 1)
        self.assertEqual(self.auditoria('referido_premio').count(), 1)

    def test_un_evento_nuevo_despues_de_ganar_no_duplica_el_premio_no_repetible(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        servicio.evaluar(self.referidor)
        self.referir(verificado_hace_dias=5)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().count(), 1)

    def test_un_nivel_repetible_emite_un_cupon_por_ciclo(self):
        self.programa(self.nivel(cantidad=2, repetible=True), dias_liberacion=0)
        for _ in range(4):
            self.referir(verificado_hace_dias=5)
        self.assertEqual(len(servicio.evaluar(self.referidor)), 2)
        self.assertEqual(sorted(self.cupones().values_list('origen_id', flat=True)),
                         [f'referido:{self.referidor.pk}:verificacion:2:1',
                          f'referido:{self.referidor.pk}:verificacion:2:2'])
        servicio.evaluar(self.referidor)
        self.assertEqual(self.cupones().count(), 2)
        self.referir(verificado_hace_dias=5)  # 5 válidos: todavía 2 ciclos
        servicio.evaluar(self.referidor)
        self.assertEqual(self.cupones().count(), 2)
        self.referir(verificado_hace_dias=5)  # 6 válidos: tercer ciclo
        self.assertEqual(len(servicio.evaluar(self.referidor)), 1)
        self.assertEqual(self.cupones().count(), 3)

    def test_los_eventos_se_cuentan_por_separado(self):
        self.programa(self.nivel(nombre='Verifica', evento='verificacion', cantidad=2),
                      self.nivel(nombre='Compra', evento='primera_compra', cantidad=3, productos=[(self.camiseta.pk, 2)]),
                      dias_liberacion=0)
        self.referir(verificado_hace_dias=5, compra=True)
        self.referir(verificado_hace_dias=5, compra=True)
        self.referir(compra=True)
        emitidos = servicio.evaluar(self.referidor)
        self.assertEqual([c.reglas['nivel']['nombre'] for c in emitidos], ['Verifica', 'Compra'])
        self.assertEqual(self.cupones().count(), 2)

    def test_dos_verificados_y_una_compra_no_alcanzan_un_nivel_de_tres_compras(self):
        self.programa(self.nivel(nombre='Compra', evento='primera_compra', cantidad=3), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        self.referir(verificado_hace_dias=5)
        self.referir(compra=True)
        self.assertEqual(servicio.evaluar(self.referidor), [])

    def test_los_en_revision_no_cuentan(self):
        self.programa(self.nivel(cantidad=2), dias_liberacion=0, referidos_por_dia=1)
        self.referir(verificado_hace_dias=5)
        self.referir(verificado_hace_dias=5)  # pasa el límite diario: en_revision
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().count(), 0)

    def test_cambiar_las_reglas_despues_de_ganar_no_reemite_ni_quita(self):
        self.programa(self.nivel(nombre='Plata', cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        servicio.evaluar(self.referidor)
        cupon = self.cupones().get()
        guardar_configuracion(self.empresa, [self.nivel(nombre='Oro', cantidad=1, tipo_premio='descuento_fijo',
                                                         valor='9', productos=[], vigencia_dias=7)])
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.referir(verificado_hace_dias=5)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().count(), 1)
        cupon.refresh_from_db()
        self.assertEqual((cupon.reglas['nivel']['nombre'], cupon.tipo, cupon.estado), ('Plata', 'productos',
                                                                                       'disponible'))

    def test_cambiar_solo_el_premio_el_nombre_la_vigencia_o_el_orden_no_emite_otro(self):
        self.programa(self.nivel(nombre='Plata', cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        servicio.evaluar(self.referidor)
        cupon = self.cupones().get()
        guardar_configuracion(self.empresa, [
            self.nivel(nombre='Bronce', cantidad=3, evento='primera_compra'),  # otro logro, aún sin cumplir
            self.nivel(nombre='Oro', cantidad=1, tipo_premio='descuento_pct', valor='20', productos=[],
                       vigencia_dias=3)])  # misma meta (verificación, 1) pero en otro orden y con otro premio
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().count(), 1)
        cupon.refresh_from_db()
        self.assertEqual((cupon.reglas['nivel']['nombre'], cupon.reglas['nivel']['orden'], cupon.tipo, cupon.estado),
                         ('Plata', 1, 'productos', 'disponible'))

    def test_cambiar_la_cantidad_de_la_meta_es_otro_logro_y_se_gana_aparte(self):
        self.programa(self.nivel(nombre='Plata', cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        servicio.evaluar(self.referidor)
        guardar_configuracion(self.empresa, [self.nivel(nombre='Plata', cantidad=2)])
        self.assertEqual(servicio.evaluar(self.referidor), [])  # solo tiene 1 de los 2 nuevos
        self.referir(verificado_hace_dias=5)
        nuevos = servicio.evaluar(self.referidor)
        self.assertEqual([c.origen_id for c in nuevos], [f'referido:{self.referidor.pk}:verificacion:2:1'])
        self.assertEqual(sorted(self.cupones().values_list('origen_id', flat=True)),
                         [f'referido:{self.referidor.pk}:verificacion:1:1',
                          f'referido:{self.referidor.pk}:verificacion:2:1'])
        servicio.evaluar(self.referidor)
        self.assertEqual(self.cupones().count(), 2)

    def test_cambiar_el_evento_de_la_meta_es_otro_logro_y_se_gana_aparte(self):
        self.programa(self.nivel(nombre='Plata', cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5, compra=True)
        servicio.evaluar(self.referidor)
        guardar_configuracion(self.empresa, [self.nivel(nombre='Plata', cantidad=1, evento='primera_compra')])
        nuevos = servicio.evaluar(self.referidor)
        self.assertEqual([c.origen_id for c in nuevos], [f'referido:{self.referidor.pk}:primera_compra:1:1'])
        self.assertEqual(self.cupones().count(), 2)
        self.assertEqual(sorted(c.reglas['nivel']['evento'] for c in self.cupones()), ['primera_compra', 'verificacion'])

    def test_un_nivel_nuevo_despues_de_cambiar_las_reglas_si_se_puede_ganar(self):
        self.programa(self.nivel(nombre='Plata', cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        servicio.evaluar(self.referidor)
        guardar_configuracion(self.empresa, [self.nivel(nombre='Plata', cantidad=1),
                                             self.nivel(nombre='Oro', cantidad=2, tipo_premio='descuento_pct',
                                                        valor='10', productos=[])])
        self.referir(verificado_hace_dias=5)
        self.assertEqual([c.reglas['nivel']['nombre'] for c in servicio.evaluar(self.referidor)], ['Oro'])
        self.assertEqual(self.cupones().count(), 2)

    def test_programa_pausado_no_emite_y_al_reactivarse_si(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        cambiar_estado(self.empresa, 'pausar')
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().count(), 0)
        cambiar_estado(self.empresa, 'activar')
        self.assertEqual(len(servicio.evaluar(self.referidor)), 1)

    def test_programa_terminado_no_emite_y_no_quita_lo_ganado(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        servicio.evaluar(self.referidor)
        cambiar_estado(self.empresa, 'terminar')
        self.referir(verificado_hace_dias=5)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().filter(estado='disponible').count(), 1)

    def test_sin_programa_no_emite_ni_falla(self):
        self.referir(verificado_hace_dias=5)
        self.assertEqual(servicio.evaluar(self.referidor), [])

    def test_un_nivel_inactivo_no_emite(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        self.empresa.programa_referidos.niveles.update(activo=False)
        self.assertEqual(servicio.evaluar(self.referidor), [])

    def test_limite_mes_del_nivel_pospone_el_premio_hasta_que_haya_cupo(self):
        self.programa(self.nivel(cantidad=1, limite_mes=1), dias_liberacion=0, referidos_por_dia=50)
        primero, segundo = self.cuenta('Segundo referidor'), self.referidor
        self.referir(primero, verificado_hace_dias=5)
        self.referir(segundo, verificado_hace_dias=5)
        self.assertEqual(len(servicio.evaluar(primero)), 1)
        self.assertEqual(servicio.evaluar(segundo), [])  # tope del nivel este mes
        self.assertEqual(self.cupones(segundo).count(), 0)
        Cupon.objects.filter(pk=self.cupones(primero).get().pk).update(creado_en=timezone.now() - timedelta(days=40))
        self.assertEqual(len(servicio.evaluar(segundo)), 1)  # el mes siguiente sí
        self.assertEqual(self.cupones(segundo).count(), 1)

    def test_limite_mes_de_un_nivel_no_frena_a_los_otros(self):
        self.programa(self.nivel(nombre='Plata', cantidad=1, limite_mes=1),
                      self.nivel(nombre='Oro', cantidad=2), dias_liberacion=0, referidos_por_dia=50)
        otro = self.cuenta('Otro')
        self.referir(otro, verificado_hace_dias=5)
        servicio.evaluar(otro)
        self.referir(verificado_hace_dias=5)
        self.referir(verificado_hace_dias=5)
        self.assertEqual([c.reglas['nivel']['nombre'] for c in servicio.evaluar(self.referidor)], ['Oro'])

    def test_premios_por_mes_de_la_empresa_frena_toda_emision(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0, premios_por_mes=1, referidos_por_dia=50)
        otro = self.cuenta('Otro')
        self.referir(otro, verificado_hace_dias=5)
        self.referir(verificado_hace_dias=5)
        self.assertEqual(len(servicio.evaluar(otro)), 1)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(Cupon.objects.filter(empresa=self.empresa, origen='referido').count(), 1)

    def test_premios_por_mes_cero_es_sin_tope(self):
        self.programa(self.nivel(cantidad=1, repetible=True), dias_liberacion=0, premios_por_mes=0,
                      referidos_por_dia=50)
        for _ in range(5):
            self.referir(verificado_hace_dias=5)
        self.assertEqual(len(servicio.evaluar(self.referidor)), 5)

    def test_el_tope_mensual_de_otra_empresa_no_afecta(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0, premios_por_mes=1)
        producto_b = Producto.objects.create(empresa=self.otra, nombre='Gorra', precio=Decimal('4'), stock=9,
                                             estado='disponible')
        self.programa(self.nivel(cantidad=1, productos=[(producto_b.pk, 1)]), empresa=self.otra,
                      dias_liberacion=0, premios_por_mes=1)
        referidor_b = self.cuenta('Referidor B', empresa=self.otra)
        self.referir(referidor_b, verificado_hace_dias=5)
        self.referir(verificado_hace_dias=5)
        self.assertEqual(len(servicio.evaluar(referidor_b)), 1)
        self.assertEqual(len(servicio.evaluar(self.referidor)), 1)
        self.assertEqual(Cupon.objects.get(cuenta=referidor_b).empresa, self.otra)

    def test_un_producto_borrado_no_rompe_la_evaluacion_ni_deja_cupon_a_medias(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        Producto.objects.filter(pk=self.camiseta.pk).delete()
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(self.cupones().count(), 0)
        self.assertEqual(self.auditoria('referido_premio_pendiente').count(), 1)

    def test_el_descuento_se_emite_con_su_valor(self):
        self.programa(self.nivel(cantidad=1, tipo_premio='descuento_pct', valor='15', productos=[]),
                      dias_liberacion=0)
        self.referir(verificado_hace_dias=5)
        servicio.evaluar(self.referidor)
        cupon = self.cupones().get()
        self.assertEqual((cupon.tipo, cupon.valor), ('descuento_pct', Decimal('15.00')))
        self.assertEqual(cupon.reglas['nivel']['valor'], '15.00')

    def test_los_referidos_de_otra_empresa_no_cuentan(self):
        self.programa(self.nivel(cantidad=1), dias_liberacion=0)
        referidor_b = self.cuenta('Referidor B', empresa=self.otra)
        self.referir(referidor_b, verificado_hace_dias=5)
        self.assertEqual(servicio.evaluar(self.referidor), [])
        self.assertEqual(servicio.evaluar(referidor_b), [])  # la empresa B no tiene programa
        self.assertEqual(Cupon.objects.count(), 0)
