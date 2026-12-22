"""Referidos R1a (S2, S3, S4, S7, S12): pantalla del dueño, buscador de productos, estado y permisos."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import caches
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from dashboard.templatetags.menu_lateral import calcular_menu_activo
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from productos.models import Producto
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

from .configuracion import guardar_configuracion
from .models import NivelProductoPremio, NivelReferido, ProgramaReferidos

CLAVE = 'Clave-segura-123'
JSON = {'HTTP_ACCEPT': 'application/json', 'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


def nivel_post(i=0, **extra):
    datos = {'nombre': 'Plata', 'evento': 'verificacion', 'cantidad': '3', 'vigencia_dias': '30', 'limite_mes': '0',
             'tipo_premio': 'descuento_fijo', 'valor': '5'}
    datos.update(extra)
    return {f'nivel-{i}-{campo}': valor for campo, valor in datos.items()}


class Base(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.empresa, self.dueno = crear_empresa_con_dueno('vref-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('vref-b')
        self.camiseta = Producto.objects.create(empresa=self.empresa, nombre='Camiseta roja', precio=Decimal('10'),
                                                stock=5, estado='disponible')
        self.gorra = Producto.objects.create(empresa=self.empresa, nombre='Gorra azul', precio=Decimal('5'),
                                             stock=3, estado='disponible')
        self.ajeno = Producto.objects.create(empresa=self.otra, nombre='Camiseta ajena', precio=Decimal('9'),
                                             stock=9, estado='disponible')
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

    def mensajes(self, respuesta):
        """Los mensajes de ESTA petición: los que se mostraron en la página o, si redirigió, los que dejó en cola."""
        if respuesta.context is not None and 'messages' in respuesta.context:
            return [str(m) for m in respuesta.context['messages']]
        return [str(m) for m in respuesta.wsgi_request._messages._queued_messages]

    def guardar_inicial(self, empresa=None):
        producto = self.ajeno if empresa == self.otra else self.camiseta
        guardar_configuracion(empresa or self.empresa, [
            {'nombre': 'Plata', 'evento': 'verificacion', 'cantidad': 3, 'tipo_premio': 'productos', 'valor': '',
             'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': [(producto.pk, 2)]}])

    def niveles(self, empresa=None):
        return list(NivelReferido.objects.filter(programa__empresa=empresa or self.empresa)
                    .values_list('pk', 'nombre'))


class PantallaTests(Base):
    def test_el_dueno_ve_la_pantalla_con_un_nivel_vacio_y_el_programa_pausado(self):
        respuesta = self.client.get(reverse('programa_referidos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Programa de referidos')
        self.assertContains(respuesta, 'Pausado')
        self.assertContains(respuesta, 'name="nivel-0-nombre"')
        self.assertContains(respuesta, 'Agregar nivel')
        self.assertEqual(ProgramaReferidos.objects.get(empresa=self.empresa).estado, 'pausado')

    def test_muestra_los_niveles_guardados_con_su_vista_previa_y_solo_los_de_su_empresa(self):
        self.guardar_inicial()
        guardar_configuracion(self.otra, [{'nombre': 'Nivel secreto', 'evento': 'verificacion', 'cantidad': 1,
                                           'tipo_premio': 'descuento_fijo', 'valor': '5', 'vigencia_dias': 10,
                                           'productos': []}])
        respuesta = self.client.get(reverse('programa_referidos'))
        self.assertContains(respuesta, 'value="Plata"')
        self.assertContains(respuesta, 'Invita a 3 amigos que verifiquen su cuenta y gana 2 × Camiseta roja.')
        self.assertContains(respuesta, 'Camiseta roja')
        self.assertNotContains(respuesta, 'Nivel secreto')

    def test_avisa_en_la_pantalla_de_productos_sin_stock_o_eliminados(self):
        self.guardar_inicial()
        self.camiseta.stock, self.camiseta.estado = 0, 'vendido'
        self.camiseta.save()
        self.assertContains(self.client.get(reverse('programa_referidos')), 'Sin stock')
        self.camiseta.delete()
        respuesta = self.client.get(reverse('programa_referidos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Este producto ya no existe: quítalo')

    def test_el_menu_tiene_el_grupo_referidos_y_marca_la_pagina(self):
        respuesta = self.client.get(reverse('programa_referidos'))
        self.assertContains(respuesta, 'data-grupo="referidos"')
        self.assertContains(respuesta, 'aria-current="page"')
        self.assertEqual(calcular_menu_activo('programa_referidos'),
                         {'grupo': 'referidos', 'opcion': 'programa_referidos', 'exacta': True})
        self.assertEqual(calcular_menu_activo('guardar_programa_referidos')['grupo'], 'referidos')


class GuardarTests(Base):
    def test_guardar_crea_los_niveles_y_avisa_con_un_toast(self):
        datos = {**nivel_post(0), **nivel_post(1, nombre='Oro', cantidad='6', tipo_premio='productos', valor='',
                                                evento='primera_compra'),
                 'nivel-1-producto': [str(self.camiseta.pk), str(self.gorra.pk)],
                 'nivel-1-cantidad-producto': ['1', '2'], 'referidos_por_dia': '7'}
        respuesta = self.client.post(reverse('guardar_programa_referidos'), datos)
        self.assertRedirects(respuesta, reverse('programa_referidos'))
        self.assertEqual(self.mensajes(respuesta), ['Programa de referidos guardado.'])
        self.assertEqual([n[1] for n in self.niveles()], ['Plata', 'Oro'])
        self.assertEqual(NivelProductoPremio.objects.filter(nivel__nombre='Oro').count(), 2)
        self.assertEqual(ProgramaReferidos.de(self.empresa).referidos_por_dia, 7)

    def test_un_error_muestra_toasts_conserva_lo_escrito_y_no_guarda_nada(self):
        self.guardar_inicial()
        antes = self.niveles()
        respuesta = self.client.post(reverse('guardar_programa_referidos'), {
            **nivel_post(0, nombre='Mala', cantidad='5'), **nivel_post(1, nombre='Peor', cantidad='3')})
        self.assertEqual(respuesta.status_code, 200)
        mensajes = self.mensajes(respuesta)
        self.assertTrue(any('Nivel 2 «Peor»' in m and 'nivel anterior' in m for m in mensajes))
        self.assertContains(respuesta, 'value="Mala"')
        self.assertContains(respuesta, 'value="Peor"')
        self.assertEqual(self.niveles(), antes)

    def test_un_producto_de_otra_empresa_se_rechaza_sin_revelar_su_nombre(self):
        respuesta = self.client.post(reverse('guardar_programa_referidos'), {
            **nivel_post(0, tipo_premio='productos', valor=''), 'nivel-0-producto': [str(self.ajeno.pk)],
            'nivel-0-cantidad-producto': ['1']})
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(any('ya no existe en tu tienda' in m for m in self.mensajes(respuesta)))
        self.assertNotContains(respuesta, 'Camiseta ajena')
        self.assertEqual(self.niveles(), [])

    def test_un_producto_sin_stock_avisa_pero_guarda(self):
        self.gorra.stock, self.gorra.estado = 0, 'vendido'
        self.gorra.save()
        respuesta = self.client.post(reverse('guardar_programa_referidos'), {
            **nivel_post(0, tipo_premio='productos', valor=''), 'nivel-0-producto': [str(self.gorra.pk)],
            'nivel-0-cantidad-producto': ['1']})
        self.assertEqual(respuesta.status_code, 302)
        mensajes = self.mensajes(respuesta)
        self.assertTrue(any('Gorra azul' in m and 'sin stock' in m for m in mensajes))
        self.assertEqual(len(self.niveles()), 1)

    def test_guardar_en_una_empresa_no_toca_a_la_otra(self):
        self.guardar_inicial(self.otra)
        otros = self.niveles(self.otra)
        self.client.post(reverse('guardar_programa_referidos'), nivel_post(0, nombre='Mio'))
        self.assertEqual(self.niveles(self.otra), otros)
        self.assertEqual([n[1] for n in self.niveles()], ['Mio'])

    def test_basura_en_el_formulario_nunca_da_error_500(self):
        basuras = [{}, {'nivel-0-nombre': '\x00', 'nivel-0-evento': 'x' * 5000},
                   {**nivel_post(0, cantidad='1e99', valor='NaN', vigencia_dias='-3')},
                   {**nivel_post(0, tipo_premio='productos', valor=''), 'nivel-0-producto': ['abc', '', '9' * 30],
                    'nivel-0-cantidad-producto': ['x']},
                   {f'nivel-{i}-nombre': 'x' for i in range(300)},
                   {'nivel-abc-nombre': 'x', 'referidos_por_dia': 'mucho', 'premios_por_mes': '-1'}]
        for datos in basuras:
            with self.subTest(datos=str(datos)[:40]):
                self.assertIn(self.client.post(reverse('guardar_programa_referidos'), datos).status_code, (200, 302))
        self.assertEqual(self.niveles(), [])


class EstadoTests(Base):
    def cambiar(self, accion):
        return self.client.post(reverse('estado_programa_referidos'), {'accion': accion})

    def test_activar_pausar_y_terminar_con_su_toast(self):
        self.guardar_inicial()
        for accion, estado, texto in [('activar', 'activo', 'Programa activado.'), ('pausar', 'pausado', 'pausado'),
                                      ('activar', 'activo', 'activado'), ('terminar', 'terminado', 'terminado')]:
            respuesta = self.cambiar(accion)
            self.assertRedirects(respuesta, reverse('programa_referidos'))
            self.assertIn(texto, self.mensajes(respuesta)[0])
            self.assertEqual(ProgramaReferidos.de(self.empresa).estado, estado)
        self.assertEqual(len(self.niveles()), 1)

    def test_sin_niveles_no_se_activa_y_la_basura_no_rompe(self):
        respuesta = self.cambiar('activar')
        self.assertIn('al menos un nivel', self.mensajes(respuesta)[0])
        self.assertEqual(ProgramaReferidos.de(self.empresa).estado, 'pausado')
        for accion in ('', 'borrar', 'x' * 5000, '\x00'):
            self.assertEqual(self.cambiar(accion).status_code, 302)
        self.assertEqual(self.client.post(reverse('estado_programa_referidos')).status_code, 302)

    def test_cambiar_el_estado_solo_afecta_a_mi_empresa(self):
        self.guardar_inicial()
        self.cambiar('activar')
        self.assertEqual(ProgramaReferidos.de(self.otra).estado, 'pausado')


class BuscadorTests(Base):
    def buscar(self, q=None, **extra):
        return self.client.get(reverse('buscar_productos_referidos'), {'q': q} if q is not None else {}, **JSON, **extra)

    def test_devuelve_solo_productos_de_mi_empresa_filtrados_por_texto(self):
        nombres = [r['nombre'] for r in self.buscar('camiseta').json()['resultados']]
        self.assertEqual(nombres, ['Camiseta roja'])
        todos = [r['nombre'] for r in self.buscar().json()['resultados']]
        self.assertEqual(todos, ['Camiseta roja', 'Gorra azul'])
        self.assertEqual(self.buscar('ajena').json()['resultados'], [])

    def test_indica_si_el_producto_esta_disponible(self):
        self.gorra.stock, self.gorra.estado = 0, 'vendido'
        self.gorra.save()
        por_nombre = {r['nombre']: r for r in self.buscar().json()['resultados']}
        self.assertTrue(por_nombre['Camiseta roja']['disponible'])
        self.assertFalse(por_nombre['Gorra azul']['disponible'])

    def test_limita_los_resultados_y_aguanta_texto_raro(self):
        for i in range(30):
            Producto.objects.create(empresa=self.empresa, nombre=f'Taza {i:02d}', precio=Decimal('1'), stock=1,
                                    estado='disponible')
        self.assertEqual(len(self.buscar('taza').json()['resultados']), 20)
        for q in ('%', '_', '\x00', 'x' * 5000, "'; drop table--", '😀'):
            self.assertEqual(self.buscar(q).status_code, 200)

    def test_sin_el_modulo_en_el_plan_responde_403_json_o_redirige(self):
        plan = plan_con_modulos('ventas', 'productos', nombre='Sin referidos')
        empresa, dueno = crear_empresa_con_dueno('sin-ref', plan=plan)
        Producto.objects.create(empresa=empresa, nombre='Privado', precio=Decimal('1'), stock=1, estado='disponible')
        self.client.force_login(dueno)
        respuesta = self.buscar('')
        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(respuesta.json()['success'])
        self.assertNotContains(respuesta, 'Privado', status_code=403)
        self.assertEqual(self.client.get(reverse('buscar_productos_referidos'), {'q': ''}).status_code, 302)

    def test_sin_sesion_o_sin_permiso_no_lo_ve(self):
        cajero = self.empleado('cajero', {'ventas': ['ver', 'crear']})
        self.client.force_login(cajero)
        self.assertIn(self.buscar('').status_code, (302, 403))
        self.client.logout()
        self.assertEqual(self.buscar('').status_code, 302)

    def test_solo_acepta_get(self):
        self.assertEqual(self.client.post(reverse('buscar_productos_referidos'), {'q': 'x'}).status_code, 405)


class PermisosTests(Base):
    def test_un_plan_sin_referidos_bloquea_al_dueno_y_oculta_el_grupo_del_menu(self):
        plan = plan_con_modulos('ventas', 'productos', 'clientes', nombre='Sin referidos')
        empresa, dueno = crear_empresa_con_dueno('plan-sin', plan=plan)
        self.client.force_login(dueno)
        for nombre in ('programa_referidos',):
            respuesta = self.client.get(reverse(nombre))
            self.assertEqual(respuesta.status_code, 302)
            self.assertIn('referidos', self.mensajes(respuesta)[0])
        for nombre in ('guardar_programa_referidos', 'estado_programa_referidos'):
            self.assertEqual(self.client.post(reverse(nombre), nivel_post(0)).status_code, 302)
        self.assertFalse(ProgramaReferidos.objects.filter(empresa=empresa).exists())
        self.assertFalse(NivelReferido.objects.filter(programa__empresa=empresa).exists())
        menu = self.client.get(reverse('lista_productos'))
        self.assertEqual(menu.status_code, 200)
        self.assertNotContains(menu, 'data-grupo="referidos"')

    def test_un_empleado_con_solo_ventas_no_ve_ni_edita_el_programa(self):
        self.guardar_inicial()
        antes = self.niveles()
        cajero = self.empleado('cajero', {'ventas': ['ver', 'crear']})
        self.client.force_login(cajero)
        self.assertIn(self.client.get(reverse('programa_referidos')).status_code, (302, 403))
        self.assertIn(self.client.post(reverse('guardar_programa_referidos'), nivel_post(0, nombre='Hack')).status_code,
                      (302, 403))
        self.assertIn(self.client.post(reverse('estado_programa_referidos'), {'accion': 'activar'}).status_code,
                      (302, 403))
        self.assertEqual(self.niveles(), antes)
        self.assertEqual(ProgramaReferidos.de(self.empresa).estado, 'pausado')
        pantalla = self.client.get(reverse('canjear_cupon'))  # su pantalla sí funciona y no muestra el programa
        self.assertEqual(pantalla.status_code, 200)
        self.assertNotContains(pantalla, 'data-grupo="referidos"')

    def test_un_empleado_con_referidos_solo_ver_mira_pero_no_edita(self):
        self.guardar_inicial()
        antes = self.niveles()
        lector = self.empleado('lector', {'referidos': ['ver']})
        self.client.force_login(lector)
        respuesta = self.client.get(reverse('programa_referidos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Guardar programa')
        self.assertEqual(self.client.post(reverse('guardar_programa_referidos'), nivel_post(0)).status_code, 403)
        self.assertEqual(self.client.post(reverse('estado_programa_referidos'), {'accion': 'activar'}).status_code, 403)
        self.assertEqual(self.buscar_estado(), 403)
        self.assertEqual(self.niveles(), antes)

    def buscar_estado(self):
        return self.client.get(reverse('buscar_productos_referidos'), **JSON).status_code

    def test_un_empleado_con_referidos_editar_puede_configurar(self):
        editor = self.empleado('editor', {'referidos': ['ver', 'editar']})
        self.client.force_login(editor)
        respuesta = self.client.post(reverse('guardar_programa_referidos'), nivel_post(0))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(len(self.niveles()), 1)

    def test_las_acciones_solo_aceptan_post_y_la_pantalla_solo_get(self):
        for nombre in ('guardar_programa_referidos', 'estado_programa_referidos'):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 405)
        self.assertEqual(self.client.post(reverse('programa_referidos')).status_code, 405)

    def test_sin_sesion_redirige_al_login(self):
        self.client.logout()
        for nombre in ('programa_referidos', 'guardar_programa_referidos', 'estado_programa_referidos'):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 302)

    def test_el_otro_dueno_no_ve_ni_modifica_los_niveles_de_esta_empresa(self):
        self.guardar_inicial()
        antes = self.niveles()
        self.client.force_login(self.dueno_otra)
        self.assertNotContains(self.client.get(reverse('programa_referidos')), 'value="Plata"')
        self.client.post(reverse('guardar_programa_referidos'), nivel_post(0, nombre='Intruso'))
        self.client.post(reverse('estado_programa_referidos'), {'accion': 'activar'})
        self.assertEqual(self.niveles(), antes)
        self.assertEqual(ProgramaReferidos.de(self.empresa).estado, 'pausado')


class MapaDelMenuTests(SimpleTestCase):
    def test_la_pantalla_y_sus_acciones_pertenecen_al_grupo_referidos(self):
        for nombre in ('programa_referidos', 'guardar_programa_referidos', 'estado_programa_referidos'):
            self.assertEqual(calcular_menu_activo(nombre)['grupo'], 'referidos')
