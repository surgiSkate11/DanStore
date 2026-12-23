"""Referidos R1a (S2, S3, S4, S7, S12): programa, niveles, validaciones, estado y módulo del plan."""
import importlib
from decimal import Decimal
from unittest import mock

from django.apps import apps
from django.db import IntegrityError
from django.http import QueryDict
from django.test import SimpleTestCase, TestCase

from empresas.models import Plan
from empresas.modulos import CODIGOS_MODULOS
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from productos.models import Producto
from usuarios.models import ModuloSaaS
from ventas.models import RegistroAuditoria

from .configuracion import (ConfiguracionError, cambiar_estado, guardar_configuracion, niveles_desde_post,
                            parametros_desde_post)
from .models import MAX_NIVELES, NivelProductoPremio, NivelReferido, ProgramaReferidos
from .textos import texto_vista_previa

migracion = importlib.import_module('usuarios.migrations.0013_modulo_referidos')


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('ref-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('ref-b')
        self.camiseta = Producto.objects.create(empresa=self.empresa, nombre='Camiseta', precio=Decimal('10'),
                                                stock=5, estado='disponible')
        self.gorra = Producto.objects.create(empresa=self.empresa, nombre='Gorra', precio=Decimal('5'),
                                             stock=3, estado='disponible')
        self.ajeno = Producto.objects.create(empresa=self.otra, nombre='Ajeno', precio=Decimal('9'),
                                             stock=9, estado='disponible')

    def nivel(self, **extra):
        datos = dict(nombre='Plata', evento='verificacion', cantidad=3, tipo_premio='productos', valor='',
                     vigencia_dias=30, repetible=False, limite_mes=0, productos=[(self.camiseta.pk, 1)])
        datos.update(extra)
        return datos

    def descuento(self, **extra):
        return self.nivel(**{'tipo_premio': 'descuento_fijo', 'valor': '5', 'productos': [], **extra})

    def error(self, niveles, **kwargs):
        with self.assertRaises(ConfiguracionError) as contexto:
            guardar_configuracion(self.empresa, niveles, **kwargs)
        return str(contexto.exception)

    def niveles_guardados(self, empresa=None):
        return list(NivelReferido.objects.filter(programa__empresa=empresa or self.empresa)
                    .values_list('pk', 'orden', 'nombre'))


class ProgramaTests(Base):
    def test_el_programa_nace_pausado_con_los_valores_por_defecto(self):
        programa = ProgramaReferidos.de(self.empresa)
        self.assertEqual((programa.estado, programa.referidos_por_dia, programa.premios_por_mes,
                          programa.dias_liberacion), ('pausado', 5, 50, 2))
        self.assertEqual(programa.niveles.count(), 0)

    def test_hay_un_solo_programa_por_empresa_y_cada_empresa_el_suyo(self):
        self.assertEqual(ProgramaReferidos.de(self.empresa).pk, ProgramaReferidos.de(self.empresa).pk)
        self.assertNotEqual(ProgramaReferidos.de(self.empresa).pk, ProgramaReferidos.de(self.otra).pk)
        self.assertEqual(ProgramaReferidos.objects.count(), 2)


class NivelesTests(Base):
    def test_guarda_hasta_seis_niveles_en_orden(self):
        niveles = [self.nivel(nombre=f'Nivel {i}', cantidad=i) for i in range(1, MAX_NIVELES + 1)]
        guardar_configuracion(self.empresa, niveles)
        self.assertEqual([n[1] for n in self.niveles_guardados()], [1, 2, 3, 4, 5, 6])

    def test_siete_niveles_se_rechazan_y_no_se_guarda_nada(self):
        guardar_configuracion(self.empresa, [self.nivel()])
        antes = self.niveles_guardados()
        mensaje = self.error([self.nivel(nombre=f'N{i}', cantidad=i) for i in range(1, MAX_NIVELES + 2)])
        self.assertIn('máximo 6 niveles', mensaje)
        self.assertEqual(self.niveles_guardados(), antes)

    def test_sin_niveles_se_rechaza(self):
        self.assertIn('Agrega al menos un nivel', self.error([]))

    def test_cantidades_incoherentes_se_rechazan_con_mensaje_claro_y_sin_guardar(self):
        mensaje = self.error([self.nivel(nombre='Plata', cantidad=5), self.nivel(nombre='Oro', cantidad=3)])
        self.assertIn('Nivel 2 «Oro»', mensaje)
        self.assertIn('pide 3', mensaje)
        self.assertIn('nivel anterior', mensaje)
        self.assertEqual(self.niveles_guardados(), [])

    def test_cantidad_igual_a_la_del_nivel_anterior_tambien_es_incoherente(self):
        self.assertIn('Nivel 2', self.error([self.nivel(cantidad=3), self.nivel(nombre='Oro', cantidad=3)]))

    def test_la_coherencia_se_mide_dentro_de_cada_evento_y_sin_contar_los_repetibles(self):
        guardar_configuracion(self.empresa, [
            self.nivel(nombre='A', evento='verificacion', cantidad=5),
            self.nivel(nombre='B', evento='primera_compra', cantidad=2),  # otro evento: no choca con A
            self.nivel(nombre='C', evento='verificacion', cantidad=1, repetible=True),  # «cada 1»: no cuenta
            self.nivel(nombre='D', evento='verificacion', cantidad=6),
        ])
        self.assertEqual(len(self.niveles_guardados()), 4)

    def test_premio_de_productos_pide_al_menos_un_producto(self):
        self.assertIn('al menos un producto', self.error([self.nivel(productos=[])]))

    def test_producto_de_otra_empresa_se_rechaza_y_no_se_guarda_nada(self):
        mensaje = self.error([self.nivel(productos=[(self.ajeno.pk, 1)])])
        self.assertIn('no existe en tu tienda', mensaje)
        self.assertNotIn('Ajeno', mensaje)
        self.assertEqual(self.niveles_guardados(), [])
        self.assertEqual(NivelProductoPremio.objects.count(), 0)

    def test_producto_repetido_o_con_cantidad_cero_se_rechaza(self):
        self.assertIn('repetido', self.error([self.nivel(productos=[(self.camiseta.pk, 1), (self.camiseta.pk, 2)])]))
        self.assertIn('cantidad', self.error([self.nivel(productos=[(self.camiseta.pk, 0)])]))

    def test_producto_sin_stock_avisa_pero_guarda(self):
        agotado = Producto.objects.create(empresa=self.empresa, nombre='Agotado', precio=Decimal('4'),
                                          stock=0, estado='vendido')
        avisos = guardar_configuracion(self.empresa, [self.nivel(productos=[(agotado.pk, 1), (self.camiseta.pk, 1)])])
        self.assertEqual(len(avisos), 1)
        self.assertIn('Agotado', avisos[0])
        self.assertIn('sin stock', avisos[0])
        self.assertEqual(NivelProductoPremio.objects.filter(producto=agotado).count(), 1)

    def test_producto_con_menos_stock_que_el_premio_avisa(self):
        avisos = guardar_configuracion(self.empresa, [self.nivel(productos=[(self.gorra.pk, 4)])])
        self.assertEqual(len(avisos), 1)

    def test_descuento_debe_ser_mayor_que_cero_y_el_porcentaje_no_pasa_de_100(self):
        for valor in ('0', '0.004', '-5', '', 'abc', 'NaN', 'Infinity', '1e3'):
            with self.subTest(valor=valor):
                self.assertIn('mayor que 0', self.error([self.descuento(valor=valor)]))
        self.assertIn('100', self.error([self.nivel(tipo_premio='descuento_pct', valor='100.01', productos=[])]))
        self.assertIn('descuento', self.error([self.descuento(valor='99999999999')]))
        guardar_configuracion(self.empresa, [self.nivel(tipo_premio='descuento_pct', valor='100', productos=[])])
        nivel = NivelReferido.objects.get(programa__empresa=self.empresa)
        self.assertEqual((nivel.tipo_premio, nivel.valor, nivel.productos.count()), ('descuento_pct', Decimal('100'), 0))

    def test_descuento_fijo_acepta_coma_decimal_y_redondea_a_centavos(self):
        guardar_configuracion(self.empresa, [self.descuento(valor='2,505')])
        self.assertEqual(NivelReferido.objects.get(programa__empresa=self.empresa).valor, Decimal('2.51'))

    def test_vigencia_cantidad_nombre_y_evento_validos(self):
        for campo, valor, texto in [('vigencia_dias', 0, 'vigencia'), ('vigencia_dias', 366, 'vigencia'),
                                    ('cantidad', 0, 'cantidad'), ('nombre', '  ', 'nombre'),
                                    ('nombre', 'x' * 81, 'nombre'), ('evento', 'otro', 'evento'),
                                    ('tipo_premio', 'otro', 'premio'), ('limite_mes', -1, 'límite')]:
            with self.subTest(campo=campo, valor=valor):
                self.assertIn(texto, self.error([self.nivel(**{campo: valor})]).lower())

    def test_guardar_reemplaza_los_niveles_y_no_toca_a_otra_empresa(self):
        guardar_configuracion(self.otra, [self.descuento(nombre='De la otra')])
        guardar_configuracion(self.empresa, [self.nivel(nombre='Viejo')])
        viejo = self.niveles_guardados()
        guardar_configuracion(self.empresa, [self.nivel(nombre='Nuevo', productos=[(self.gorra.pk, 2)]),
                                             self.nivel(nombre='Mejor', cantidad=9)])
        self.assertEqual([n[2] for n in self.niveles_guardados()], ['Nuevo', 'Mejor'])
        self.assertTrue(set(viejo).isdisjoint(self.niveles_guardados()))
        self.assertEqual([n[2] for n in self.niveles_guardados(self.otra)], ['De la otra'])
        self.assertEqual(NivelProductoPremio.objects.get(nivel__nombre='Nuevo').nombre, 'Gorra')

    def test_un_error_de_validacion_deja_intactos_los_niveles_anteriores(self):
        guardar_configuracion(self.empresa, [self.nivel(nombre='Uno'), self.nivel(nombre='Dos', cantidad=6)])
        antes = self.niveles_guardados()
        self.error([self.nivel(nombre='Bueno'), self.nivel(nombre='Malo', cantidad=1)])
        self.assertEqual(self.niveles_guardados(), antes)
        self.assertEqual(NivelProductoPremio.objects.count(), 2)

    def test_un_fallo_de_la_base_a_mitad_de_guardar_revierte_todo(self):
        guardar_configuracion(self.empresa, [self.nivel(nombre='Uno')])
        antes = self.niveles_guardados()
        with mock.patch('referidos.configuracion.NivelProductoPremio.objects.bulk_create', side_effect=IntegrityError):
            mensaje = self.error([self.nivel(nombre='Nuevo')])
        self.assertIn('Inténtalo de nuevo', mensaje)
        self.assertEqual(self.niveles_guardados(), antes)

    def test_la_validacion_junta_todos_los_errores(self):
        with self.assertRaises(ConfiguracionError) as contexto:
            guardar_configuracion(self.empresa, [self.nivel(nombre=''), self.nivel(cantidad=0, vigencia_dias=0)])
        self.assertGreaterEqual(len(contexto.exception.errores), 3)

    def test_parametros_se_guardan_y_validan(self):
        guardar_configuracion(self.empresa, [self.nivel()], parametros={'referidos_por_dia': '8', 'premios_por_mes': '0',
                                                                        'dias_liberacion': '7'})
        programa = ProgramaReferidos.de(self.empresa)
        self.assertEqual((programa.referidos_por_dia, programa.premios_por_mes, programa.dias_liberacion), (8, 0, 7))
        for parametros in ({'referidos_por_dia': '0'}, {'referidos_por_dia': 'x'}, {'premios_por_mes': '-1'},
                           {'dias_liberacion': '31'}):
            with self.subTest(parametros=parametros):
                self.error([self.nivel(nombre='Otro')], parametros=parametros)
                programa.refresh_from_db()
                self.assertEqual((programa.referidos_por_dia, programa.dias_liberacion), (8, 7))
                self.assertEqual(self.niveles_guardados()[0][2], 'Plata')

    def test_guardar_deja_auditoria_sin_datos_personales(self):
        guardar_configuracion(self.empresa, [self.nivel()], usuario=self.dueno)
        registro = RegistroAuditoria.objects.get(empresa=self.empresa, accion='referidos_configurar')
        self.assertEqual((registro.usuario, registro.datos['niveles']), (self.dueno, 1))

    def test_entrada_basura_nunca_produce_un_error_inesperado(self):
        basura = [None, '', 'abc', '1e9', '9' * 50, {}, [], '😀', '\x00', -1, 10 ** 30, 1.5, True, 'x' * 5000]
        for valor in basura:
            for campo in ('nombre', 'evento', 'cantidad', 'tipo_premio', 'valor', 'vigencia_dias', 'limite_mes'):
                with self.subTest(campo=campo, valor=repr(valor)[:20]):
                    try:
                        guardar_configuracion(self.empresa, [self.nivel(**{campo: valor})])
                    except ConfiguracionError:
                        pass
            for productos in ([(valor, valor)], [valor], valor, [(self.camiseta.pk, valor)], [(valor, 1)]):
                with self.subTest(productos=repr(productos)[:30]):
                    try:
                        guardar_configuracion(self.empresa, [self.nivel(productos=productos)])
                    except ConfiguracionError:
                        pass
        for niveles in (None, 'x', 5, [None], ['x'], [[]]):
            with self.subTest(niveles=repr(niveles)):
                with self.assertRaises(ConfiguracionError):
                    guardar_configuracion(self.empresa, niveles)
        for parametros in (None, 'x', {'referidos_por_dia': None}, {'x': 1}):
            try:
                guardar_configuracion(self.empresa, [self.nivel()], parametros=parametros)
            except ConfiguracionError:
                pass


class LecturaDelFormularioTests(SimpleTestCase):
    def test_lee_los_niveles_en_orden_de_indice_con_sus_productos(self):
        post = QueryDict(mutable=True)
        post.update({'nivel-1-nombre': 'Oro', 'nivel-1-cantidad': '9', 'nivel-0-nombre': 'Plata',
                     'nivel-0-evento': 'verificacion', 'nivel-0-repetible': 'on', 'nivel-0-valor': '5'})
        post.setlist('nivel-0-producto', ['7', '8'])
        post.setlist('nivel-0-cantidad-producto', ['1', '2'])
        niveles = niveles_desde_post(post)
        self.assertEqual([n['nombre'] for n in niveles], ['Plata', 'Oro'])
        self.assertEqual(niveles[0]['productos'], [('7', '1'), ('8', '2')])
        self.assertTrue(niveles[0]['repetible'])
        self.assertFalse(niveles[1]['repetible'])

    def test_basura_en_el_formulario_no_rompe_la_lectura(self):
        post = QueryDict(mutable=True)
        post.update({'nivel-abc-nombre': 'x', 'nivel--1-nombre': 'x', 'nivel-99999999999999999999-nombre': 'x',
                     'nivel-0-': 'x', 'nivel': 'x', 'nivel-0-nombre': 'x' * 10000})
        post.setlist('nivel-0-producto', ['1', '2', '3'])
        post.setlist('nivel-0-cantidad-producto', ['1'])
        niveles = niveles_desde_post(post)
        self.assertEqual(len(niveles), 1)
        self.assertEqual(len(niveles[0]['nombre']), 200)
        self.assertEqual(len(niveles[0]['productos']), 3)

    def test_nunca_lee_mas_de_cien_niveles(self):
        post = QueryDict(mutable=True)
        post.update({f'nivel-{i}-nombre': 'x' for i in range(500)})
        self.assertLessEqual(len(niveles_desde_post(post)), 100)

    def test_lee_los_parametros_como_texto(self):
        post = QueryDict('referidos_por_dia=3&premios_por_mes=&otro=1')
        self.assertEqual(parametros_desde_post(post), {'referidos_por_dia': '3', 'premios_por_mes': '',
                                                       'dias_liberacion': None})


class EstadoTests(Base):
    def test_activar_pausar_y_terminar(self):
        guardar_configuracion(self.empresa, [self.nivel()])
        self.assertEqual(cambiar_estado(self.empresa, 'activar', self.dueno).estado, 'activo')
        self.assertEqual(cambiar_estado(self.empresa, 'pausar', self.dueno).estado, 'pausado')
        self.assertEqual(cambiar_estado(self.empresa, 'activar', self.dueno).estado, 'activo')
        self.assertEqual(cambiar_estado(self.empresa, 'terminar', self.dueno).estado, 'terminado')
        self.assertEqual(ProgramaReferidos.de(self.empresa).estado, 'terminado')
        self.assertEqual(RegistroAuditoria.objects.filter(accion='referidos_estado', empresa=self.empresa).count(), 4)

    def test_no_se_activa_sin_niveles_y_el_estado_no_cambia(self):
        with self.assertRaises(ConfiguracionError) as contexto:
            cambiar_estado(self.empresa, 'activar', self.dueno)
        self.assertIn('al menos un nivel', str(contexto.exception))
        self.assertEqual(ProgramaReferidos.de(self.empresa).estado, 'pausado')

    def test_pasar_al_mismo_estado_o_a_uno_desconocido_se_rechaza(self):
        with self.assertRaises(ConfiguracionError) as contexto:
            cambiar_estado(self.empresa, 'pausar')
        self.assertIn('ya está pausado', str(contexto.exception))
        for accion in ('', 'borrar', None, 5, 'ACTIVAR '):
            with self.subTest(accion=accion), self.assertRaises(ConfiguracionError):
                cambiar_estado(self.empresa, accion)

    def test_cambiar_el_estado_no_borra_los_niveles_y_afecta_solo_a_su_empresa(self):
        guardar_configuracion(self.empresa, [self.nivel()])
        guardar_configuracion(self.otra, [self.descuento()])
        cambiar_estado(self.empresa, 'activar')
        cambiar_estado(self.empresa, 'terminar')
        self.assertEqual(len(self.niveles_guardados()), 1)
        self.assertEqual(ProgramaReferidos.de(self.otra).estado, 'pausado')


class VistaPreviaTests(SimpleTestCase):
    def previa(self, **extra):
        datos = dict(evento='verificacion', cantidad=3, tipo_premio='productos', valor=0, vigencia_dias=30,
                     repetible=False, productos=[('Camiseta', 2), ('Gorra', 1)])
        datos.update(extra)
        return texto_vista_previa(**datos)

    def test_texto_de_productos_y_verificacion(self):
        self.assertEqual(self.previa(), 'Invita a 3 amigos que verifiquen su cuenta y gana 2 × Camiseta y 1 × Gorra. '
                                        'Válido por 30 días.')

    def test_texto_de_descuentos_singular_y_repetible(self):
        self.assertEqual(self.previa(evento='primera_compra', cantidad=1, tipo_premio='descuento_pct',
                                     valor=Decimal('12.50'), vigencia_dias=1, repetible=True),
                         'Invita a 1 amigo que haga su primera compra y gana un 12.5% de descuento. '
                         'Se repite cada amigo. Válido por 1 día.')
        self.assertIn('un descuento de $5.00', self.previa(tipo_premio='descuento_fijo', valor=Decimal('5')))
        self.assertIn('gana 2 × Camiseta.', self.previa(productos=[('Camiseta', 2)]))


class ModuloDelPlanTests(TestCase):
    def test_el_modulo_esta_en_los_codigos_y_en_el_plan_de_prueba_por_defecto(self):
        self.assertIn('referidos', CODIGOS_MODULOS)
        self.assertIn('referidos', set(plan_con_modulos().modulos.values_list('codigo', flat=True)))

    def test_la_migracion_crea_el_modulo_sin_darlo_a_ningun_plan(self):
        ModuloSaaS.objects.filter(codigo='referidos').delete()
        existente = Plan.objects.create(nombre='Existente')
        existente.modulos.add(ModuloSaaS.objects.get_or_create(codigo='ventas', defaults={'nombre': 'Ventas'})[0])
        migracion.crear_modulo_referidos(apps, None)
        modulo = ModuloSaaS.objects.get(codigo='referidos')
        self.assertEqual((modulo.nombre, modulo.icono), ('Referidos', 'bi-people'))
        self.assertEqual(modulo.planes.count(), 0)
        self.assertNotIn('referidos', set(existente.modulos.values_list('codigo', flat=True)))

    def test_la_migracion_es_repetible_y_no_pisa_un_modulo_existente(self):
        ModuloSaaS.objects.filter(codigo='referidos').update(nombre='Mis referidos')
        migracion.crear_modulo_referidos(apps, None)
        migracion.crear_modulo_referidos(apps, None)
        self.assertEqual(ModuloSaaS.objects.filter(codigo='referidos').count(), 1)
        self.assertEqual(ModuloSaaS.objects.get(codigo='referidos').nombre, 'Mis referidos')
