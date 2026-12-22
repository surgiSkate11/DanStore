"""Referidos R3 (S4, S11): panel de resultados y costos del dueño, y ranking con consentimiento."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes import consentimientos
from clientes.cuentas import crear_cuenta
from clientes.models import ConsentimientoCliente
from cupones import servicio as cupones
from cupones.models import Cupon
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from productos.models import Producto
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

from . import panel, servicio
from .configuracion import cambiar_estado, guardar_configuracion
from .models import Referido
from .tests_r1b import CLAVE, cedula_valida

SIN_CONSENTIMIENTO = 'Cliente sin consentimiento'


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.empresa, self.dueno = crear_empresa_con_dueno('r3pan-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('r3pan-b')
        self.contador = 0
        self.camiseta = Producto.objects.create(empresa=self.empresa, nombre='Camiseta', precio=Decimal('10'),
                                                stock=50, estado='disponible')
        self.referidor = self.cuenta('Rita Referidora')
        self.client.force_login(self.dueno)

    def cuenta(self, nombre, empresa=None):
        self.contador += 1
        empresa = empresa or self.empresa
        return crear_cuenta(empresa, nombre, f'09944{self.contador:05d}', f'z{self.contador}-{empresa.slug}@example.com',
                            CLAVE, cedula=cedula_valida(f'04{self.contador:07d}'))

    def referir(self, referidor=None, estado='valido', hace_dias=0):
        referidor = referidor or self.referidor
        referido = Referido.objects.create(
            empresa=referidor.empresa, referidor=referidor, referido=self.cuenta('Referido', referidor.empresa),
            origen='invitacion', estado=estado)
        if hace_dias:
            Referido.objects.filter(pk=referido.pk).update(creado_en=timezone.now() - timedelta(days=hace_dias))
        return referido

    def premio(self, estado='disponible', tipo='descuento_fijo', valor='5', reglas=None, cuenta=None, productos=(),
               origen='referido', vence_en=None):
        cuenta = cuenta or self.referidor
        cupon, _ = cupones.emitir(cuenta.empresa, cuenta, origen=origen, descripcion='Premio de prueba', tipo=tipo,
                                  valor=Decimal(valor) if tipo != 'productos' else 0, productos=productos,
                                  reglas=reglas if reglas is not None else {})
        cambios = {'estado': estado}
        if vence_en:
            cambios['vence_en'] = vence_en
        Cupon.objects.filter(pk=cupon.pk).update(**cambios)
        return cupon

    def datos(self, empresa=None):
        return panel.estadisticas(empresa or self.empresa)

    def consentir(self, cuenta):
        consentimientos.otorgar(cuenta, ConsentimientoCliente.SORTEOS)

    def empleado(self, nombre, permisos):
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre=f'Cargo {nombre}', permisos_detallados=permisos)
        for codigo in permisos:
            cargo.modulos_permitidos.add(ModuloSaaS.objects.get_or_create(codigo=codigo, defaults={'nombre': codigo})[0])
        usuario = User.objects.create_user(nombre, password=CLAVE)
        UserProfile.objects.update_or_create(user=usuario, defaults={'empresa': self.empresa, 'rol': 'employee',
                                                                      'cargo': cargo})
        return usuario


class ConteosTests(Base):
    def test_referidos_del_mes_y_en_revision_solo_de_la_empresa(self):
        self.referir()
        self.referir(estado='en_revision')
        self.referir(estado='rechazado')
        self.referir(hace_dias=70)  # de un mes anterior
        self.referir(self.cuenta('Olga', self.otra))
        self.referir(self.cuenta('Olga2', self.otra), estado='en_revision')
        datos = self.datos()
        self.assertEqual(datos['referidos_mes'], 3)  # válidos, en revisión y rechazados creados este mes
        self.assertEqual(datos['en_revision'], 1)
        self.assertEqual(self.datos(self.otra)['en_revision'], 1)

    def test_premios_emitidos_canjeados_y_vencidos_solo_de_referidos_de_la_empresa(self):
        pasado = timezone.now() - timedelta(days=1)
        self.premio()
        self.premio(estado='canjeado')
        self.premio(estado='canjeado')
        self.premio(estado='vencido')
        self.premio(vence_en=pasado)  # disponible pero ya pasó la fecha: cuenta como vencido
        self.premio(estado='anulado')
        self.premio(origen='manual')  # el cupón manual no es un premio de referidos
        self.premio(estado='canjeado', cuenta=self.cuenta('Olga', self.otra))
        datos = self.datos()
        self.assertEqual(datos['premios_emitidos'], 6)
        self.assertEqual(datos['premios_canjeados'], 2)
        self.assertEqual(datos['premios_vencidos'], 2)
        self.assertEqual(datos['premios_disponibles'], 1)

    def test_una_empresa_sin_datos_muestra_ceros(self):
        datos = self.datos(self.otra)
        for clave in ('referidos_mes', 'en_revision', 'premios_emitidos', 'premios_canjeados', 'premios_vencidos'):
            self.assertEqual(datos[clave], 0)
        self.assertEqual(datos['costo_estimado'], Decimal('0.00'))
        self.assertEqual(datos['top'], [])


class CostoTests(Base):
    def regla(self, tipo, valor='0', productos=()):
        return {'nivel': {'tipo_premio': tipo, 'valor': valor, 'productos': list(productos)}}

    def test_suma_descuentos_fijos_y_productos_canjeados_a_su_precio(self):
        self.premio(estado='canjeado', reglas=self.regla('descuento_fijo', '5.00'))
        self.premio(estado='canjeado', tipo='productos', productos=[(self.camiseta, 2)], reglas=self.regla(
            'productos', productos=[{'producto_id': self.camiseta.pk, 'nombre': 'Camiseta', 'cantidad': 2,
                                     'precio': '8.50'}]))
        self.assertEqual(self.datos()['costo_estimado'], Decimal('22.00'))  # 5 + 2 × 8.50 (el precio de la copia)

    def test_sin_precio_en_la_copia_usa_el_precio_actual_del_producto(self):
        self.premio(estado='canjeado', tipo='productos', productos=[(self.camiseta, 3)], reglas=self.regla(
            'productos', productos=[{'producto_id': self.camiseta.pk, 'nombre': 'Camiseta', 'cantidad': 3}]))
        self.assertEqual(self.datos()['costo_estimado'], Decimal('30.00'))

    def test_un_producto_ya_borrado_o_de_otra_empresa_no_suma_ni_rompe(self):
        ajeno = Producto.objects.create(empresa=self.otra, nombre='Ajeno', precio=Decimal('99'), stock=5,
                                        estado='disponible')
        self.premio(estado='canjeado', tipo='productos', productos=[(self.camiseta, 1)], reglas=self.regla(
            'productos', productos=[{'producto_id': ajeno.pk, 'nombre': 'Ajeno', 'cantidad': 1},
                                    {'producto_id': 987654, 'nombre': 'Borrado', 'cantidad': 1},
                                    {'producto_id': None, 'nombre': 'Sin id', 'cantidad': 1}]))
        self.assertEqual(self.datos()['costo_estimado'], Decimal('0.00'))

    def test_los_porcentajes_se_cuentan_pero_no_se_suman_al_costo(self):
        self.premio(estado='canjeado', tipo='descuento_pct', valor='20', reglas=self.regla('descuento_pct', '20.00'))
        datos = self.datos()
        self.assertEqual(datos['costo_estimado'], Decimal('0.00'))
        self.assertEqual(datos['canjeados_porcentaje'], 1)

    def test_solo_cuentan_los_canjeados_de_la_empresa(self):
        self.premio(reglas=self.regla('descuento_fijo', '5.00'))  # disponible
        self.premio(estado='anulado', reglas=self.regla('descuento_fijo', '5.00'))
        self.premio(estado='canjeado', origen='manual', reglas=self.regla('descuento_fijo', '5.00'))
        self.premio(estado='canjeado', cuenta=self.cuenta('Olga', self.otra), reglas=self.regla('descuento_fijo', '5.00'))
        self.assertEqual(self.datos()['costo_estimado'], Decimal('0.00'))

    def test_sin_reglas_usa_el_valor_del_cupon(self):
        self.premio(estado='canjeado', valor='7.00', reglas={})
        self.assertEqual(self.datos()['costo_estimado'], Decimal('7.00'))

    def test_la_copia_de_reglas_de_los_premios_nuevos_lleva_el_precio_del_producto(self):
        guardar_configuracion(self.empresa, [
            {'nombre': 'Plata', 'evento': 'verificacion', 'cantidad': 1, 'tipo_premio': 'productos', 'valor': '',
             'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': [(self.camiseta.pk, 2)]}],
            parametros={'referidos_por_dia': 50, 'dias_liberacion': 0})
        cambiar_estado(self.empresa, 'activar')
        referido = self.referir()
        Referido.objects.filter(pk=referido.pk).update(verificado_en=timezone.now() - timedelta(days=1))
        cupon = servicio.evaluar(self.referidor)[0]
        self.assertEqual(cupon.reglas['nivel']['productos'][0]['precio'], '10.00')
        Producto.objects.filter(pk=self.camiseta.pk).update(precio=Decimal('15'))  # el precio de hoy ya no cambia el costo
        Cupon.objects.filter(pk=cupon.pk).update(estado='canjeado')
        self.assertEqual(self.datos()['costo_estimado'], Decimal('20.00'))


class RankingTests(Base):
    def test_ordena_por_referidos_validos_y_solo_cuenta_los_validos(self):
        otro = self.cuenta('Tomas Top')
        for _ in range(3):
            self.referir(otro)
        self.referir(otro, estado='en_revision')
        self.referir(otro, estado='rechazado')
        self.referir(self.referidor)
        self.referir(self.cuenta('Olga', self.otra))
        top = self.datos()['top']
        self.assertEqual([(f['validos']) for f in top], [3, 1])

    def test_el_nombre_solo_sale_con_consentimiento_vigente(self):
        con = self.cuenta('Carla Consentida')
        revocada = self.cuenta('Rosa Revocada')
        for cuenta in (con, revocada, self.referidor):
            self.referir(cuenta)
        self.consentir(con)
        self.consentir(revocada)
        consentimientos.revocar(revocada, ConsentimientoCliente.SORTEOS)
        # Otra finalidad no sirve para el ranking.
        consentimientos.otorgar(self.referidor, ConsentimientoCliente.PROMOCIONES)
        nombres = {f['nombre'] for f in self.datos()['top']}
        self.assertEqual(nombres, {'Carla Consentida', SIN_CONSENTIMIENTO})
        pantalla = self.client.get(reverse('panel_referidos'))
        self.assertContains(pantalla, 'Carla Consentida')
        self.assertContains(pantalla, SIN_CONSENTIMIENTO)
        self.assertNotContains(pantalla, 'Rosa Revocada')
        self.assertNotContains(pantalla, 'Rita Referidora')

    def test_los_sin_consentimiento_no_filtran_ningun_dato_personal(self):
        self.referir(self.referidor)
        fila = self.datos()['top'][0]
        self.assertEqual(fila['nombre'], SIN_CONSENTIMIENTO)
        self.assertEqual(set(fila), {'nombre', 'validos', 'premios'})
        self.assertNotContains(self.client.get(reverse('panel_referidos')), self.referidor.email)

    def test_el_consentimiento_de_otra_empresa_no_vale(self):
        self.referir(self.referidor)
        ajena = self.cuenta('Rita', self.otra)  # otra cuenta con el mismo nombre en la otra tienda
        self.consentir(ajena)
        self.assertEqual(self.datos()['top'][0]['nombre'], SIN_CONSENTIMIENTO)

    def test_muestra_a_lo_sumo_diez_y_cuenta_los_premios_ganados(self):
        for i in range(12):
            self.referir(self.cuenta(f'Cliente {i}'))
        self.premio()
        self.premio(estado='canjeado')
        self.assertEqual(len(self.datos()['top']), panel.TOP_REFERIDORES)
        self.assertEqual(sum(f['premios'] for f in self.datos()['top']), 0)  # los premios son de `self.referidor`
        self.referir()
        self.assertEqual(self.datos()['top'][0]['premios'], 2)


class PantallaTests(Base):
    def test_el_dueno_ve_el_panel_con_los_numeros(self):
        self.referir()
        self.referir(estado='en_revision')
        self.premio(estado='canjeado', valor='5.00')
        respuesta = self.client.get(reverse('panel_referidos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Resultados de referidos')
        self.assertContains(respuesta, 'Por revisar')
        self.assertContains(respuesta, '$5.00')

    def test_no_muestra_nada_de_otra_empresa(self):
        self.referir(self.cuenta('Olga Otra', self.otra))
        self.premio(estado='canjeado', valor='77.00', cuenta=self.cuenta('Olga2', self.otra))
        respuesta = self.client.get(reverse('panel_referidos'))
        self.assertNotContains(respuesta, '77.00')
        self.assertNotContains(respuesta, 'Olga')

    def test_permisos(self):
        self.client.force_login(self.empleado('lector', {'referidos': ['ver']}))
        self.assertEqual(self.client.get(reverse('panel_referidos')).status_code, 200)
        self.client.force_login(self.empleado('cajero', {'ventas': ['ver', 'crear']}))
        self.assertIn(self.client.get(reverse('panel_referidos')).status_code, (302, 403))
        plan = plan_con_modulos('ventas', nombre='Sin referidos panel')
        _, dueno = crear_empresa_con_dueno('r3pan-sin', plan=plan)
        self.client.force_login(dueno)
        self.assertEqual(self.client.get(reverse('panel_referidos')).status_code, 302)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('panel_referidos')).status_code, 302)

    def test_solo_acepta_get(self):
        self.assertEqual(self.client.post(reverse('panel_referidos')).status_code, 405)

    def test_al_abrirlo_corre_el_respaldo_perezoso_una_vez_por_hora(self):
        vencido = self.premio(vence_en=timezone.now() - timedelta(hours=1))
        self.client.get(reverse('panel_referidos'))
        vencido.refresh_from_db()
        self.assertEqual(vencido.estado, 'vencido')
