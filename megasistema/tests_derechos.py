"""Mega sistema T10 / F8 (S11 de odd/tasks/mega-m1.md): derechos del comprador sobre su cuenta global.

Desvincular un negocio, revocar promociones, descargar mis datos y eliminar la cuenta (anonimiza, conserva ventas).
Aislamiento A/B (negocios) y X/Y (compradores) obligatorio; `clientes.Cliente` global nunca se crea.
"""
import json
import re
from datetime import timedelta
from unittest import mock

from django.apps import apps
from django.contrib.auth.hashers import is_password_usable, make_password
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from clientes import consentimientos as consentimientos_tienda
from clientes.cuentas import crear_cuenta
from clientes.models import Cliente, CuentaCliente
from ventas.models import Venta

from . import activacion, consentimientos, derechos, enlace
from .consentimientos import VERSION_TEXTOS
from .models import AjustesMega, Comprador, ConsentimientoComprador, VinculoComprador
from .tests import crear_negocio
from .tests_comprador import CLAVE_COMPRADOR
from .tests_enlace import ENLACE, EnlaceBase, pedido

PROMOCIONES = 'promociones'
SORTEOS = 'sorteos_ranking'
TERMINOS = ConsentimientoComprador.TERMINOS_PLATAFORMA


def instantanea(modelo, **filtro):
    """Todas las filas de un modelo (como diccionarios) para comparar antes/después."""
    return list(modelo.objects.filter(**filtro).order_by('pk').values())


class DerechosBase(EnlaceBase):
    def setUp(self):
        super().setUp()
        consentimientos.otorgar(self.x, TERMINOS)
        consentimientos.otorgar(self.y, TERMINOS)
        self.vx_a = self.vincular(self.x, self.a)
        self.vx_b = self.vincular(self.x, self.b)
        self.vy_a = self.vincular(self.y, self.a)
        self.cx = self.entrar_como(self.x)
        self.cy = self.entrar_como(self.y)

    def url_negocio(self, nombre, empresa):
        return reverse(nombre, args=[empresa.slug])

    def sin_cambios_en_y(self, antes):
        self.assertEqual(antes, self.estado_de(self.y, self.vy_a))

    def estado_de(self, comprador, *vinculos):
        return {
            'comprador': instantanea(Comprador, pk=comprador.pk),
            'vinculos': instantanea(VinculoComprador, comprador=comprador),
            'consentimientos': instantanea(ConsentimientoComprador, comprador=comprador),
            'cuentas': instantanea(CuentaCliente, pk__in=[v.cuenta_id for v in vinculos]),
        }


# ── Desvincular un negocio ──────────────────────────────────────────────────────────────────────────────────────

class DesvincularServicioTests(DerechosBase):
    def test_revocar_marca_el_vinculo_y_su_consentimiento_y_no_toca_la_cuenta_ni_las_ventas(self):
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11')
        cuentas, ventas = instantanea(CuentaCliente), instantanea(Venta)
        self.assertTrue(enlace.revocar(self.x, self.vx_a))
        self.vx_a.refresh_from_db()
        self.assertIsNotNone(self.vx_a.revocado_en)
        self.assertFalse(consentimientos.vigente(self.x, ENLACE, vinculo=self.vx_a))
        self.assertEqual(ConsentimientoComprador.objects.filter(vinculo=self.vx_a, revocado_en__isnull=False).count(), 1)
        self.assertEqual(instantanea(CuentaCliente), cuentas)  # la cuenta del negocio sigue siendo del negocio
        self.assertEqual(instantanea(Venta), ventas)
        self.assertIsNone(enlace.vinculo_activo(self.x, self.a))

    def test_desvincular_a_no_toca_b_ni_a_y(self):
        antes_b = self.estado_de(self.x, self.vx_b)
        antes_y = self.estado_de(self.y, self.vy_a)
        enlace.revocar(self.x, self.vx_a)
        self.assertEqual(instantanea(VinculoComprador, pk=self.vx_b.pk),
                         [v for v in antes_b['vinculos'] if v['id'] == self.vx_b.pk])
        self.assertTrue(consentimientos.vigente(self.x, ENLACE, vinculo=self.vx_b))
        self.assertIsNotNone(enlace.vinculo_activo(self.x, self.b))
        self.assertEqual(antes_y, self.estado_de(self.y, self.vy_a))

    def test_x_no_puede_revocar_el_vinculo_de_y(self):
        antes = self.estado_de(self.y, self.vy_a)
        self.assertFalse(enlace.revocar(self.x, self.vy_a))
        self.assertEqual(antes, self.estado_de(self.y, self.vy_a))

    def test_revocar_dos_veces_o_un_vinculo_ya_revocado_devuelve_false_sin_escribir(self):
        self.assertTrue(enlace.revocar(self.x, self.vx_a))
        revocado = VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en
        self.assertFalse(enlace.revocar(self.x, self.vx_a))
        self.assertEqual(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en, revocado)

    def test_mis_pedidos_deja_de_mostrar_ese_negocio(self):
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11')
        pedido(self.b, cuenta=self.vx_b.cuenta, total='22.22')
        enlace.revocar(self.x, self.vx_a)
        pedidos = list(enlace.pedidos_del_comprador(self.x))
        self.assertEqual([p.empresa for p in pedidos], [self.b])

    def test_se_puede_volver_a_vincular_despues_de_desvincular(self):
        enlace.revocar(self.x, self.vx_a)
        resultado = self.enlazar(self.x, self.a)
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        self.assertEqual(resultado.vinculo.pk, self.vx_a.pk)

    def test_si_algo_falla_a_mitad_no_queda_revocado_a_medias(self):
        with mock.patch('megasistema.enlace.consentimientos.revocar', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                enlace.revocar(self.x, self.vx_a)
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)


class DesvincularPantallaTests(DerechosBase):
    def setUp(self):
        super().setUp()
        self.ruta = self.url_negocio('comprador_desenlazar', self.a)

    def test_la_ruta(self):
        self.assertEqual(self.ruta, '/explorar/cuenta/negocios/panaderia/desenlazar/')

    def test_el_get_pide_confirmacion_con_casilla_sin_marcar_y_no_cambia_nada(self):
        antes = self.estado_de(self.x, self.vx_a, self.vx_b)
        respuesta = self.cx.get(self.ruta)
        html = respuesta.content.decode()
        self.assertContains(respuesta, 'Panaderia')
        casilla = re.search(r'<input[^>]*name="confirmo"[^>]*>', html)
        self.assertIsNotNone(casilla)
        self.assertNotIn('checked', casilla.group(0))
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertIn('method="post"', html)
        self.assertEqual(antes, self.estado_de(self.x, self.vx_a, self.vx_b))

    def test_sin_confirmacion_no_se_desvincula(self):
        respuesta = self.cx.post(self.ruta, {})
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Marca la casilla para confirmar')
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)

    def test_con_confirmacion_desvincula_y_mis_pedidos_ya_no_lo_muestra(self):
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11')
        pedido(self.b, cuenta=self.vx_b.cuenta, total='22.22')
        respuesta = self.cx.post(self.ruta, {'confirmo': 'on'})
        self.assertRedirects(respuesta, reverse('comprador_cuenta'), fetch_redirect_response=False)
        self.assertIsNotNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)
        html = self.cx.get(reverse('comprador_pedidos')).content.decode()
        self.assertNotIn('11.11', html)
        self.assertIn('22.22', html)

    def test_aislamiento_x_y_x_no_desvincula_a_y_manipulando_el_post(self):
        antes = self.estado_de(self.y, self.vy_a)
        self.cx.post(self.ruta, {'confirmo': 'on', 'comprador_id': self.y.pk, 'comprador': self.y.pk,
                                 'vinculo': self.vy_a.pk, 'id': self.vy_a.pk, 'slug': self.b.slug,
                                 'empresa': self.b.pk})
        self.assertEqual(antes, self.estado_de(self.y, self.vy_a))
        self.assertIsNotNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vx_b.pk).revocado_en)

    def test_un_negocio_donde_no_estoy_vinculado_es_404_y_no_toca_a_quien_si_lo_esta(self):
        z = self.crear_activo('z@example.com', 'Zoe Zu')
        cz = self.entrar_como(z)
        antes = self.estado_de(self.x, self.vx_a)
        for metodo in ('get', 'post'):
            respuesta = getattr(cz, metodo)(self.ruta, {'confirmo': 'on'} if metodo == 'post' else {})
            self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(antes, self.estado_de(self.x, self.vx_a))
        self.assertEqual(self.cx.get(self.url_negocio('comprador_desenlazar', crear_negocio('otra')[0])).status_code, 404)
        self.assertEqual(self.cx.post(reverse('comprador_desenlazar', args=['no-existe']), {'confirmo': 'on'}).status_code, 404)

    def test_si_el_vinculo_ya_estaba_revocado_avisa_en_lugar_de_callar(self):
        # Carrera: el vínculo se revoca entre que se abre la pantalla y se confirma; `revocar` devuelve False.
        with mock.patch('megasistema.views_derechos.enlace.revocar', return_value=False):
            respuesta = self.cx.post(self.ruta, {'confirmo': 'on'}, follow=True)
        self.assertContains(respuesta, 'Este negocio ya estaba desvinculado.')
        self.assertNotContains(respuesta, 'Desvinculaste')

    def test_al_desvincular_bien_el_aviso_es_de_exito(self):
        respuesta = self.cx.post(self.ruta, {'confirmo': 'on'}, follow=True)
        self.assertContains(respuesta, 'Desvinculaste Panaderia')
        self.assertNotContains(respuesta, 'ya estaba desvinculado')

    def test_un_vinculo_ya_revocado_es_404(self):
        self.cx.post(self.ruta, {'confirmo': 'on'})
        self.assertEqual(self.cx.post(self.ruta, {'confirmo': 'on'}).status_code, 404)

    def test_funciona_aunque_el_negocio_haya_perdido_la_tienda(self):
        from empresas.models import SuscripcionEmpresa
        SuscripcionEmpresa.objects.filter(empresa=self.a).update(fecha_vencimiento=timezone.now() - timedelta(days=1))
        self.cx.post(self.ruta, {'confirmo': 'on'})
        self.assertIsNotNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)

    def test_sin_sesion_y_csrf(self):
        self.assertRedirects(Client().post(self.ruta, {'confirmo': 'on'}), reverse('comprador_ingresar'),
                             fetch_redirect_response=False)
        sin_token = Client(enforce_csrf_checks=True)
        sesion = sin_token.session
        sesion['comprador_id'] = self.x.pk
        sesion.save()
        self.assertEqual(sin_token.post(self.ruta, {'confirmo': 'on'}).status_code, 403)
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)

    def test_otros_metodos_responden_405(self):
        self.assertEqual(self.cx.put(self.ruta).status_code, 405)


# ── Revocar promociones ─────────────────────────────────────────────────────────────────────────────────────────

class RevocarPromocionesTests(DerechosBase):
    def setUp(self):
        super().setUp()
        for vinculo in (self.vx_a, self.vx_b, self.vy_a):
            consentimientos_tienda.otorgar(vinculo.cuenta, PROMOCIONES)
            consentimientos_tienda.otorgar(vinculo.cuenta, SORTEOS)
        self.ruta = self.url_negocio('comprador_revocar_promociones', self.a)

    def vigentes(self, vinculo):
        return (consentimientos_tienda.vigente(vinculo.cuenta, PROMOCIONES),
                consentimientos_tienda.vigente(vinculo.cuenta, SORTEOS))

    def test_la_ruta(self):
        self.assertEqual(self.ruta, '/explorar/cuenta/negocios/panaderia/promociones/revocar/')

    def test_servicio_revoca_promociones_y_sorteos_solo_de_esa_cuenta(self):
        self.assertTrue(enlace.promociones_vigentes(self.vx_a))
        self.assertTrue(enlace.revocar_promociones(self.x, self.vx_a))
        self.assertEqual(self.vigentes(self.vx_a), (False, False))
        self.assertEqual(self.vigentes(self.vx_b), (True, True))  # el otro negocio de X
        self.assertEqual(self.vigentes(self.vy_a), (True, True))  # el mismo negocio, otro comprador
        self.assertFalse(enlace.promociones_vigentes(self.vx_a))
        self.assertFalse(enlace.revocar_promociones(self.x, self.vx_a))  # ya no había nada

    def test_no_toca_los_consentimientos_de_la_plataforma_ni_el_vinculo(self):
        antes = self.estado_de(self.x, self.vx_a, self.vx_b)
        enlace.revocar_promociones(self.x, self.vx_a)
        despues = self.estado_de(self.x, self.vx_a, self.vx_b)
        self.assertEqual(antes['consentimientos'], despues['consentimientos'])
        self.assertEqual(antes['vinculos'], despues['vinculos'])

    def test_x_no_puede_revocar_las_promociones_de_y(self):
        self.assertFalse(enlace.revocar_promociones(self.x, self.vy_a))
        self.assertEqual(self.vigentes(self.vy_a), (True, True))

    def test_un_vinculo_revocado_no_permite_revocar_promociones(self):
        VinculoComprador.objects.filter(pk=self.vx_a.pk).update(revocado_en=timezone.now())  # sin pasar por `revocar`
        self.assertFalse(enlace.revocar_promociones(self.x, self.vx_a))
        self.assertEqual(self.vigentes(self.vx_a), (True, True))

    def test_la_pantalla_revoca_y_avisa(self):
        respuesta = self.cx.post(self.ruta)
        self.assertRedirects(respuesta, reverse('comprador_cuenta'), fetch_redirect_response=False)
        self.assertEqual(self.vigentes(self.vx_a), (False, False))
        self.assertEqual(self.vigentes(self.vx_b), (True, True))
        self.assertEqual(self.vigentes(self.vy_a), (True, True))
        otra = self.cx.post(self.ruta, follow=True)
        self.assertContains(otra, 'No tienes promociones activas en Panaderia')

    def test_solo_post_con_csrf_y_con_vinculo_vigente(self):
        self.assertEqual(self.cx.get(self.ruta).status_code, 405)
        sin_token = Client(enforce_csrf_checks=True)
        sesion = sin_token.session
        sesion['comprador_id'] = self.x.pk
        sesion.save()
        self.assertEqual(sin_token.post(self.ruta).status_code, 403)
        z = self.crear_activo('z@example.com', 'Zoe Zu')
        self.assertEqual(self.entrar_como(z).post(self.ruta).status_code, 404)
        self.assertRedirects(Client().post(self.ruta), reverse('comprador_ingresar'), fetch_redirect_response=False)
        self.assertEqual(self.vigentes(self.vx_a), (True, True))

    def test_campos_manipulados_no_cambian_a_quien_se_revoca(self):
        self.cx.post(self.ruta, {'comprador_id': self.y.pk, 'vinculo': self.vy_a.pk, 'cuenta': self.vy_a.cuenta_id})
        self.assertEqual(self.vigentes(self.vy_a), (True, True))
        self.assertEqual(self.vigentes(self.vx_a), (False, False))

    def test_la_cuenta_ofrece_el_boton_solo_donde_hay_promociones_activas(self):
        consentimientos_tienda.revocar(self.vx_b.cuenta, PROMOCIONES)
        consentimientos_tienda.revocar(self.vx_b.cuenta, SORTEOS)
        html = self.cx.get(reverse('comprador_cuenta')).content.decode()
        self.assertIn(self.url_negocio('comprador_revocar_promociones', self.a), html)
        self.assertNotIn(self.url_negocio('comprador_revocar_promociones', self.b), html)
        self.assertIn(self.url_negocio('comprador_desenlazar', self.a), html)
        self.assertIn(self.url_negocio('comprador_desenlazar', self.b), html)

    def test_no_se_crea_ni_modifica_nada_mas_en_las_tablas_de_clientes(self):
        filas = ConsentimientoComprador.objects.count()
        from clientes.models import ConsentimientoCliente
        total = ConsentimientoCliente.objects.count()
        self.cx.post(self.ruta)
        self.assertEqual(ConsentimientoCliente.objects.count(), total)  # solo se marcó la fecha de revocación
        self.assertEqual(ConsentimientoComprador.objects.count(), filas)


# ── Descargar mis datos ─────────────────────────────────────────────────────────────────────────────────────────

class DescargarTests(DerechosBase):
    def setUp(self):
        super().setUp()
        self.ruta = reverse('comprador_descargar')
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11', nombre='Pedido de Xavier')
        pedido(self.b, cuenta=self.vx_b.cuenta, total='22.22', estado='completada')
        pedido(self.a, cuenta=self.vy_a.cuenta, total='77.77', nombre='Pedido de Yolanda')
        enlace.revocar(self.x, self.vx_b)  # B queda revocado: sus pedidos no salen
        Comprador.objects.filter(pk=self.x.pk).update(codigo_hash='a' * 64, codigo_vence=timezone.now())

    def bajar(self, cliente=None, **params):
        respuesta = (cliente or self.cx).get(self.ruta, params)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta, json.loads(respuesta.content.decode('utf-8'))

    def test_la_ruta(self):
        self.assertEqual(self.ruta, '/explorar/cuenta/descargar/')

    def test_es_un_json_adjunto_y_sin_cache(self):
        respuesta, _ = self.bajar()
        self.assertTrue(respuesta['Content-Type'].startswith('application/json'))
        self.assertRegex(respuesta['Content-Disposition'], r'^attachment; filename="[\w.-]+\.json"$')
        self.assertIn('no-store', respuesta['Cache-Control'])

    def test_trae_perfil_consentimientos_vinculos_y_pedidos_de_x(self):
        _, datos = self.bajar()
        self.assertEqual((datos['perfil']['nombre'], datos['perfil']['correo'], datos['perfil']['telefono']),
                         ('Xavier Xu', 'x@example.com', '0991111111'))
        for clave in ('creado_en', 'correo_verificado_en', 'ultimo_ingreso'):
            self.assertIn(clave, datos['perfil'])
        finalidades = sorted((c['finalidad'], c['negocio']) for c in datos['consentimientos'])
        self.assertEqual(finalidades, [(ENLACE, 'Ferreteria'), (ENLACE, 'Panaderia'), (TERMINOS, None)])
        for c in datos['consentimientos']:
            self.assertEqual(c['version'], VERSION_TEXTOS)
            self.assertIn('otorgado_en', c)
            self.assertIn('revocado_en', c)
        revocados = {c['negocio']: c['revocado_en'] for c in datos['consentimientos'] if c['finalidad'] == ENLACE}
        self.assertIsNone(revocados['Panaderia'])
        self.assertIsNotNone(revocados['Ferreteria'])
        vinculos = {v['negocio']: v for v in datos['vinculos']}
        self.assertEqual(set(vinculos), {'Panaderia', 'Ferreteria'})
        self.assertIsNone(vinculos['Panaderia']['revocado_en'])
        self.assertIsNotNone(vinculos['Ferreteria']['revocado_en'])
        self.assertIn('creado_en', vinculos['Panaderia'])
        # Pedidos: solo de negocios vinculados y NO revocados.
        self.assertEqual([(p['negocio'], p['total'], p['estado']) for p in datos['pedidos']],
                         [('Panaderia', '11.11', 'Recibido')])
        self.assertIn('fecha', datos['pedidos'][0])
        self.assertIn('numero', datos['pedidos'][0])

    def test_nada_de_otros_compradores_ni_de_negocios_no_vinculados(self):
        respuesta, _ = self.bajar()
        texto = respuesta.content.decode('utf-8')
        for ajeno in ('Yolanda', 'y@example.com', '0992222222', '77.77', '22.22'):
            self.assertNotIn(ajeno, texto)
        _, de_y = self.bajar(cliente=self.cy)
        self.assertEqual(de_y['perfil']['correo'], 'y@example.com')
        self.assertEqual([p['total'] for p in de_y['pedidos']], ['77.77'])
        propio = self.cy.get(self.ruta).content.decode('utf-8')
        for ajeno in ('Xavier', 'x@example.com', '0991111111', '11.11'):
            self.assertNotIn(ajeno, propio)

    def test_sin_secretos(self):
        respuesta, datos = self.bajar()
        texto = respuesta.content.decode('utf-8')
        hash_x = Comprador.objects.get(pk=self.x.pk).password
        self.assertNotIn(hash_x, texto)
        self.assertNotIn('md5$', texto)
        self.assertNotIn('pbkdf2', texto)
        self.assertNotIn('a' * 64, texto)
        self.assertNotIn(CLAVE_COMPRADOR, texto)
        for prohibida in ('password', 'codigo_hash', 'codigo_vence', 'intentos_codigo', 'token'):
            self.assertNotIn(prohibida, texto.lower())
        for token in Venta.objects.values_list('token', flat=True):
            self.assertNotIn(str(token), texto)

    def test_parametros_manipulados_no_cambian_de_quien_son_los_datos(self):
        for params in ({'comprador': self.y.pk}, {'comprador_id': self.y.pk}, {'id': self.y.pk},
                       {'email': 'y@example.com'}, {'vinculo': self.vy_a.pk}):
            _, datos = self.bajar(**params)
            self.assertEqual(datos['perfil']['correo'], 'x@example.com', params)

    def test_solo_get_y_sin_sesion_va_al_ingreso(self):
        self.assertEqual(self.cx.post(self.ruta).status_code, 405)
        self.assertRedirects(Client().get(self.ruta), reverse('comprador_ingresar'), fetch_redirect_response=False)

    def test_descargar_no_cambia_nada(self):
        antes = (self.estado_de(self.x, self.vx_a, self.vx_b), instantanea(Venta), instantanea(CuentaCliente))
        self.bajar()
        self.assertEqual(antes, (self.estado_de(self.x, self.vx_a, self.vx_b), instantanea(Venta),
                                 instantanea(CuentaCliente)))

    def test_trae_todos_los_pedidos_no_solo_la_primera_pagina(self):
        for i in range(25):
            pedido(self.a, cuenta=self.vx_a.cuenta, total=f'{i + 100}.00')
        _, datos = self.bajar()
        self.assertEqual(len(datos['pedidos']), 26)

    def test_los_acentos_salen_legibles(self):
        Comprador.objects.filter(pk=self.x.pk).update(nombre='José Ñandú')
        respuesta, datos = self.bajar()
        self.assertEqual(datos['perfil']['nombre'], 'José Ñandú')
        self.assertIn('José Ñandú', respuesta.content.decode('utf-8'))


# ── Eliminar mi cuenta ──────────────────────────────────────────────────────────────────────────────────────────

class EliminarTests(DerechosBase):
    def setUp(self):
        super().setUp()
        self.ruta = reverse('comprador_eliminar')
        self.venta_a = pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11')
        self.venta_b = pedido(self.b, cuenta=self.vx_b.cuenta, total='22.22')
        pedido(self.a, cuenta=self.vy_a.cuenta, total='77.77')

    def confirmar(self, cliente=None, **extra):
        datos = {'password': CLAVE_COMPRADOR, 'confirmo': 'on'}
        datos.update(extra)
        return (cliente or self.cx).post(self.ruta, {k: v for k, v in datos.items() if v is not None})

    def todo_megasistema(self):
        filas = []
        for modelo in apps.get_app_config('megasistema').get_models():
            filas.extend(json.dumps(f, default=str, ensure_ascii=False) for f in modelo.objects.values())
        return '\n'.join(filas)

    def test_la_ruta(self):
        self.assertEqual(self.ruta, '/explorar/cuenta/eliminar/')

    def test_el_get_pide_contrasena_y_confirmacion_con_casilla_sin_marcar(self):
        antes = instantanea(Comprador, pk=self.x.pk)
        respuesta = self.cx.get(self.ruta)
        html = respuesta.content.decode()
        self.assertContains(respuesta, 'name="password"')
        casilla = re.search(r'<input[^>]*name="confirmo"[^>]*>', html)
        self.assertIsNotNone(casilla)
        self.assertNotIn('checked', casilla.group(0))
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertEqual(instantanea(Comprador, pk=self.x.pk), antes)

    def test_sin_contrasena_con_contrasena_mala_o_sin_casilla_no_se_elimina(self):
        antes = self.estado_de(self.x, self.vx_a, self.vx_b)
        for extra, texto in (({'password': None}, 'Escribe tu contraseña'), ({'password': 'mala-clave-123'}, 'no es correcta'),
                             ({'confirmo': None}, 'Marca la casilla')):
            respuesta = self.confirmar(**extra)
            self.assertEqual(respuesta.status_code, 200, extra)
            self.assertContains(respuesta, texto)
        self.assertEqual(antes, self.estado_de(self.x, self.vx_a, self.vx_b))
        self.assertIn('comprador_id', self.cx.session)

    def test_eliminar_anonimiza_revoca_y_cierra_la_sesion(self):
        original = Comprador.objects.get(pk=self.x.pk)
        respuesta = self.confirmar()
        self.assertRedirects(respuesta, reverse('comprador_ingresar'), fetch_redirect_response=False)
        self.assertNotIn('comprador_id', self.cx.session)
        comprador = Comprador.objects.get(pk=self.x.pk)  # la fila protegida sigue (no se borra)
        self.assertFalse(comprador.activo)
        self.assertIsNotNone(comprador.eliminado_en)
        self.assertLess(timezone.now() - comprador.eliminado_en, timedelta(minutes=1))
        self.assertNotIn('x@example.com', comprador.email)
        self.assertNotIn('Xavier', comprador.nombre)
        self.assertEqual(comprador.telefono, '')
        self.assertFalse(is_password_usable(comprador.password))
        self.assertEqual((comprador.codigo_hash, comprador.codigo_vence, comprador.intentos_codigo), ('', None, 0))
        self.assertEqual(comprador.creado_en, original.creado_en)
        self.assertFalse(VinculoComprador.objects.filter(comprador=self.x, revocado_en__isnull=True).exists())
        self.assertEqual(VinculoComprador.objects.filter(comprador=self.x).count(), 2)
        self.assertFalse(ConsentimientoComprador.objects.filter(comprador=self.x, revocado_en__isnull=True).exists())
        self.assertEqual(ConsentimientoComprador.objects.filter(comprador=self.x).count(), 3)  # historial conservado

    def test_el_correo_y_el_nombre_originales_no_quedan_en_ninguna_fila_de_megasistema(self):
        self.assertIn('x@example.com', self.todo_megasistema())
        self.confirmar()
        volcado = self.todo_megasistema()
        for dato in ('x@example.com', 'Xavier Xu', '0991111111', 'Xavier'):
            self.assertNotIn(dato, volcado)
        self.assertIn('y@example.com', volcado)  # el de Y sigue

    def test_los_valores_anonimos_son_unicos_por_comprador(self):
        z = self.crear_activo('z@example.com', 'Zoe Zu')
        self.confirmar()
        self.confirmar(cliente=self.entrar_como(z))
        correos = list(Comprador.objects.filter(pk__in=[self.x.pk, z.pk]).values_list('email', flat=True))
        self.assertEqual(len(set(correos)), 2)

    def test_conserva_ventas_y_cuentas_de_los_negocios_intactas(self):
        ventas, cuentas = instantanea(Venta), instantanea(CuentaCliente)
        clientes = instantanea(Cliente)
        self.confirmar()
        self.assertEqual(instantanea(Venta), ventas)
        self.assertEqual(instantanea(CuentaCliente), cuentas)
        self.assertEqual(instantanea(Cliente), clientes)
        self.venta_a.refresh_from_db()
        self.assertEqual(self.venta_a.cuenta_cliente_id, self.vx_a.cuenta_id)

    def test_x_no_toca_nada_de_y(self):
        antes = self.estado_de(self.y, self.vy_a)
        self.confirmar(comprador_id=self.y.pk, id=self.y.pk, email='y@example.com', comprador=self.y.pk)
        self.assertEqual(antes, self.estado_de(self.y, self.vy_a))
        self.assertIsNone(Comprador.objects.get(pk=self.y.pk).eliminado_en)
        self.assertIsNotNone(Comprador.objects.get(pk=self.x.pk).eliminado_en)
        # Y sigue entrando y viendo lo suyo.
        self.assertIn('77.77', self.cy.get(reverse('comprador_pedidos')).content.decode())

    def test_con_la_contrasena_de_y_no_se_elimina_a_x(self):
        Comprador.objects.filter(pk=self.y.pk).update(password=make_password('Clave-de-Y-123456'))
        self.confirmar(password='Clave-de-Y-123456')
        self.assertIsNone(Comprador.objects.get(pk=self.x.pk).eliminado_en)

    def test_no_se_puede_entrar_con_la_cuenta_eliminada_ni_con_la_sesion_vieja(self):
        otro_navegador = self.entrar_como(self.x)
        self.confirmar()
        nuevo = Client()
        self.assertEqual(self.ingresar(email='x@example.com', cliente=nuevo).status_code, 200)
        self.assertNotIn('comprador_id', nuevo.session)
        # La sesión que quedó abierta en otro navegador ya no vale.
        self.assertRedirects(otro_navegador.get(reverse('comprador_cuenta')), reverse('comprador_ingresar'),
                             fetch_redirect_response=False)

    def test_un_segundo_envio_no_hace_nada(self):
        self.confirmar()
        antes = instantanea(Comprador, pk=self.x.pk)
        respuesta = self.confirmar()
        self.assertRedirects(respuesta, reverse('comprador_ingresar'), fetch_redirect_response=False)
        self.assertEqual(instantanea(Comprador, pk=self.x.pk), antes)

    def test_el_mismo_correo_puede_registrarse_otra_vez_como_cuenta_nueva(self):
        self.confirmar()
        mail.outbox.clear()
        nuevo = Client()
        respuesta = self.registrar(cliente=nuevo, email='x@example.com', nombre='Xavier Nuevo')
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['x@example.com'])
        self.verificar(self.codigo_enviado(), cliente=nuevo)
        comprador = Comprador.objects.get(email='x@example.com')
        self.assertNotEqual(comprador.pk, self.x.pk)
        self.assertTrue(comprador.activo)
        self.assertEqual(comprador.nombre, 'Xavier Nuevo')
        self.assertEqual(nuevo.session['comprador_id'], comprador.pk)
        # Sin vínculos ni pedidos del pasado, y la cuenta eliminada sigue anonimizada.
        self.assertContains(nuevo.get(reverse('comprador_pedidos')), 'Todavía no tienes pedidos')
        self.assertIsNotNone(Comprador.objects.get(pk=self.x.pk).eliminado_en)
        self.assertEqual(ConsentimientoComprador.objects.filter(comprador=comprador).count(), 1)

    def test_solo_post_con_csrf_y_sin_sesion(self):
        self.assertEqual(self.cx.put(self.ruta).status_code, 405)
        sin_token = Client(enforce_csrf_checks=True)
        sesion = sin_token.session
        sesion['comprador_id'] = self.x.pk
        sesion.save()
        self.assertEqual(sin_token.post(self.ruta, {'password': CLAVE_COMPRADOR, 'confirmo': 'on'}).status_code, 403)
        self.assertRedirects(Client().post(self.ruta, {'password': CLAVE_COMPRADOR, 'confirmo': 'on'}),
                             reverse('comprador_ingresar'), fetch_redirect_response=False)
        self.assertIsNone(Comprador.objects.get(pk=self.x.pk).eliminado_en)

    def test_limite_de_intentos_por_ip_y_por_comprador(self):
        estados = [self.confirmar(password='mala-clave-123').status_code for _ in range(11)]
        self.assertEqual(estados[:10], [200] * 10)
        self.assertEqual(estados[10], 429)
        self.assertEqual(self.confirmar().status_code, 429)
        self.assertIsNone(Comprador.objects.get(pk=self.x.pk).eliminado_en)

    def test_el_limite_por_comprador_no_se_reinicia_cambiando_de_ip(self):
        for i in range(20):
            respuesta = self.cx.post(self.ruta, {'password': 'mala-clave-123', 'confirmo': 'on'},
                                     REMOTE_ADDR=f'10.0.0.{i + 1}')
            self.assertEqual(respuesta.status_code, 200, i)
        respuesta = self.cx.post(self.ruta, {'password': CLAVE_COMPRADOR, 'confirmo': 'on'}, REMOTE_ADDR='10.0.1.1')
        self.assertEqual(respuesta.status_code, 429)
        self.assertIsNone(Comprador.objects.get(pk=self.x.pk).eliminado_en)

    def test_sin_vinculos_tambien_se_puede_eliminar(self):
        z = self.crear_activo('z@example.com', 'Zoe Zu')
        self.assertEqual(self.confirmar(cliente=self.entrar_como(z)).status_code, 302)
        self.assertIsNotNone(Comprador.objects.get(pk=z.pk).eliminado_en)

    def test_servicio_es_idempotente_y_atomico(self):
        self.assertTrue(derechos.eliminar_cuenta(self.x))
        self.assertFalse(derechos.eliminar_cuenta(self.x))
        antes = self.estado_de(self.y, self.vy_a)
        with mock.patch('megasistema.derechos.consentimientos.revocar', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                derechos.eliminar_cuenta(self.y)
        self.assertEqual(antes, self.estado_de(self.y, self.vy_a))

    def test_nunca_crea_clientes_globales(self):
        antes = Cliente.objects.count()
        self.confirmar()
        self.registrar(cliente=Client(), email='x@example.com')
        self.assertEqual(Cliente.objects.count(), antes)

    def test_la_cuenta_ofrece_descargar_y_eliminar(self):
        html = self.cx.get(reverse('comprador_cuenta')).content.decode()
        self.assertIn(reverse('comprador_descargar'), html)
        self.assertIn(reverse('comprador_eliminar'), html)


# ── Textos legales ──────────────────────────────────────────────────────────────────────────────────────────────

class TextosLegalesF8Tests(DerechosBase):
    def test_la_version_subio(self):
        self.assertNotEqual(VERSION_TEXTOS, '2026-12-22')
        self.assertGreater(VERSION_TEXTOS, '2026-12-22')
        for nombre in ('explorar_terminos', 'explorar_privacidad'):
            self.assertContains(self.client.get(reverse(nombre)), f'Versión {VERSION_TEXTOS}')

    def test_la_privacidad_y_eliminar_no_prometen_mas_de_lo_que_se_borra(self):
        privacidad = self.client.get(reverse('explorar_privacidad')).content.decode()
        eliminar = self.cx.get(reverse('comprador_eliminar')).content.decode()
        for html in (privacidad, eliminar):
            minusculas = html.lower()
            self.assertIn('historial de tus consentimientos', minusculas)
            self.assertIn('vínculos con negocios', minusculas)
            self.assertIn('nombre, correo y teléfono', minusculas)
            self.assertIn('pedírselo a ese negocio', minusculas)
        # Ya no afirma que tras eliminar solo queda lo que no identifica.
        self.assertNotIn('conserva solo lo que no te identifica', privacidad.lower())
        self.assertNotIn('solo lo que no te identifica', privacidad.lower())
        self.assertIn(f'Versión {VERSION_TEXTOS}', privacidad)
        self.assertEqual(VERSION_TEXTOS, '2026-12-23')  # no se publicó: no sube

    def test_la_privacidad_describe_el_enlace_y_los_derechos(self):
        html = self.client.get(reverse('explorar_privacidad')).content.decode()
        minusculas = html.lower()
        for texto in ('nombre, correo y teléfono', 'descargar', 'eliminar', 'desvincular', 'revocar',
                      'promociones', 'solo si tú lo autorizas', 'conserva'):
            self.assertIn(texto, minusculas, texto)
        self.assertNotIn('pendiente de designar', html)

    def test_la_privacidad_muestra_al_responsable_del_tratamiento(self):
        html = self.client.get(reverse('explorar_privacidad')).content.decode()
        self.assertIn('Responsable del tratamiento: Danova', html)
        self.assertIn('mentemaestra.danova@gmail.com', html)
        self.assertIn('Milagro (Ecuador)', html)
        self.assertIn('href="mailto:mentemaestra.danova@gmail.com"', html)

    def test_los_terminos_mencionan_el_enlace_con_negocios(self):
        html = self.client.get(reverse('explorar_terminos')).content.decode().lower()
        for texto in ('negocio', 'vincular', 'desvincular', 'eliminar'):
            self.assertIn(texto, html, texto)

    def test_las_paginas_legales_no_traen_casillas_premarcadas(self):
        for nombre in ('explorar_terminos', 'explorar_privacidad'):
            html = self.client.get(reverse(nombre)).content.decode()
            self.assertNotRegex(html, r'<input[^>]*checked')

    def test_la_casilla_del_registro_sigue_sin_marcar(self):
        casilla = re.search(r'<input[^>]*name="acepta_terminos"[^>]*>',
                            Client().get(reverse('comprador_registro')).content.decode())
        self.assertNotIn('checked', casilla.group(0))


# ── Promociones al desvincular y al eliminar ───────────────────────────────────────────────────────────────────

class PromocionesAlDesvincularYEliminarTests(DerechosBase):
    def setUp(self):
        super().setUp()
        for vinculo in (self.vx_a, self.vx_b, self.vy_a):
            consentimientos_tienda.otorgar(vinculo.cuenta, PROMOCIONES)
            consentimientos_tienda.otorgar(vinculo.cuenta, SORTEOS)

    def vigentes(self, vinculo):
        return (consentimientos_tienda.vigente(vinculo.cuenta, PROMOCIONES),
                consentimientos_tienda.vigente(vinculo.cuenta, SORTEOS))

    def test_desvincular_retira_las_promociones_de_ese_negocio_y_no_las_de_otros(self):
        self.assertTrue(enlace.revocar(self.x, self.vx_a))
        self.assertEqual(self.vigentes(self.vx_a), (False, False))
        self.assertEqual(self.vigentes(self.vx_b), (True, True))   # otro negocio del mismo comprador (A/B)
        self.assertEqual(self.vigentes(self.vy_a), (True, True))   # mismo negocio, otro comprador (X/Y)

    def test_la_pantalla_de_desvincular_tambien_las_retira(self):
        self.cx.post(self.url_negocio('comprador_desenlazar', self.a), {'confirmo': 'on'})
        self.assertEqual(self.vigentes(self.vx_a), (False, False))
        self.assertEqual(self.vigentes(self.vx_b), (True, True))
        self.assertEqual(self.vigentes(self.vy_a), (True, True))

    def test_sin_confirmacion_no_se_retira_nada(self):
        self.cx.post(self.url_negocio('comprador_desenlazar', self.a), {})
        self.assertEqual(self.vigentes(self.vx_a), (True, True))

    def test_x_no_puede_retirar_las_promociones_de_y_desvinculando(self):
        self.assertFalse(enlace.revocar(self.x, self.vy_a))
        self.assertEqual(self.vigentes(self.vy_a), (True, True))

    def test_desvincular_es_atomico_si_falla_el_retiro_no_se_revoca_el_vinculo(self):
        with mock.patch('megasistema.enlace.consentimientos_tienda.revocar', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                enlace.revocar(self.x, self.vx_a)
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)
        self.assertEqual(self.vigentes(self.vx_a), (True, True))

    def test_desvincular_sin_promociones_activas_funciona_igual(self):
        consentimientos_tienda.revocar(self.vx_a.cuenta, PROMOCIONES)
        consentimientos_tienda.revocar(self.vx_a.cuenta, SORTEOS)
        self.assertTrue(enlace.revocar(self.x, self.vx_a))

    def test_eliminar_retira_las_promociones_de_todos_sus_negocios_vinculados_y_no_las_de_y(self):
        respuesta = self.cx.post(reverse('comprador_eliminar'), {'password': CLAVE_COMPRADOR, 'confirmo': 'on'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.vigentes(self.vx_a), (False, False))
        self.assertEqual(self.vigentes(self.vx_b), (False, False))
        self.assertEqual(self.vigentes(self.vy_a), (True, True))

    def test_eliminar_no_toca_las_promociones_de_un_negocio_ya_desvinculado_por_otro_camino_ni_las_cuentas(self):
        cuentas = instantanea(CuentaCliente, pk__in=[self.vx_a.cuenta_id, self.vx_b.cuenta_id, self.vy_a.cuenta_id])
        derechos.eliminar_cuenta(self.x)
        despues = instantanea(CuentaCliente, pk__in=[self.vx_a.cuenta_id, self.vx_b.cuenta_id, self.vy_a.cuenta_id])
        self.assertEqual(despues, cuentas)  # la cuenta del negocio no cambia; solo se marca el consentimiento

    def test_eliminar_es_atomico_si_falla_el_retiro_no_queda_nada_a_medias(self):
        antes = self.estado_de(self.x, self.vx_a, self.vx_b)
        with mock.patch('megasistema.enlace.consentimientos_tienda.revocar', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                derechos.eliminar_cuenta(self.x)
        self.assertEqual(antes, self.estado_de(self.x, self.vx_a, self.vx_b))
        self.assertEqual(self.vigentes(self.vx_a), (True, True))

    def test_los_textos_lo_dicen(self):  # promociones al desvincular y al eliminar
        self.assertContains(self.cx.get(self.url_negocio('comprador_desenlazar', self.a)),
                            'retiraremos tus promociones y sorteos de ese negocio')
        self.assertContains(self.cx.get(reverse('comprador_eliminar')),
                            'retiraremos tus promociones y sorteos de todos los negocios vinculados')
        privacidad = self.client.get(reverse('explorar_privacidad')).content.decode()
        self.assertIn('se retiran también tus promociones y sorteos de ese negocio', privacidad)
        self.assertIn('se retiran tus promociones y sorteos de todos los negocios vinculados', privacidad)


# ── Con el registro cerrado, quien ya tiene cuenta sigue usándola ──────────────────────────────────────────────

class CuentaExistenteConRegistroCerradoTests(DerechosBase):
    def setUp(self):
        super().setUp()  # los compradores ya entraron (registro abierto); ahora se cierra
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11')
        consentimientos_tienda.otorgar(self.vx_a.cuenta, PROMOCIONES)
        activacion.cambiar_registro(self.superadmin, False, 'Se cierra para la prueba')
        self.assertFalse(AjustesMega.registro_comprador_abierto())

    def test_ingresar_y_salir(self):
        nuevo = Client()
        self.assertEqual(nuevo.get(reverse('comprador_ingresar')).status_code, 200)
        respuesta = self.ingresar(email='x@example.com', cliente=nuevo)
        self.assertRedirects(respuesta, reverse('comprador_cuenta'), fetch_redirect_response=False)
        self.assertEqual(nuevo.session['comprador_id'], self.x.pk)
        respuesta = nuevo.post(reverse('comprador_salir'))
        self.assertRedirects(respuesta, reverse('comprador_ingresar'), fetch_redirect_response=False)
        self.assertNotIn('comprador_id', nuevo.session)

    def test_ver_y_editar_la_cuenta(self):
        respuesta = self.cx.get(reverse('comprador_cuenta'))
        self.assertContains(respuesta, 'Xavier Xu')
        self.cx.post(reverse('comprador_cuenta'), {'nombre': 'Xavier Nuevo', 'telefono': '0993333333'})
        self.assertEqual(Comprador.objects.get(pk=self.x.pk).nombre, 'Xavier Nuevo')

    def test_mis_pedidos(self):
        self.assertContains(self.cx.get(reverse('comprador_pedidos')), '11.11')

    def test_descargar_mis_datos(self):
        respuesta = self.cx.get(reverse('comprador_descargar'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(json.loads(respuesta.content)['perfil']['correo'], 'x@example.com')

    def test_terminos_y_privacidad_con_o_sin_sesion(self):
        for cliente in (self.cx, Client()):
            for nombre in ('explorar_terminos', 'explorar_privacidad'):
                self.assertEqual(cliente.get(reverse(nombre)).status_code, 200)

    def test_desvincular_un_negocio_y_revocar_promociones(self):
        respuesta = self.cx.post(self.url_negocio('comprador_revocar_promociones', self.a))
        self.assertRedirects(respuesta, reverse('comprador_cuenta'), fetch_redirect_response=False)
        self.assertFalse(consentimientos_tienda.vigente(self.vx_a.cuenta, PROMOCIONES))
        respuesta = self.cx.post(self.url_negocio('comprador_desenlazar', self.a), {'confirmo': 'on'})
        self.assertRedirects(respuesta, reverse('comprador_cuenta'), fetch_redirect_response=False)
        self.assertIsNotNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)
        self.assertEqual(self.cx.get(self.url_negocio('comprador_desenlazar', self.b)).status_code, 200)

    def test_eliminar_la_cuenta(self):
        respuesta = self.cx.post(reverse('comprador_eliminar'), {'password': CLAVE_COMPRADOR, 'confirmo': 'on'})
        self.assertRedirects(respuesta, reverse('comprador_ingresar'), fetch_redirect_response=False)
        self.assertIsNotNone(Comprador.objects.get(pk=self.x.pk).eliminado_en)
        self.assertNotIn('comprador_id', self.cx.session)

    def test_vincular_un_negocio_nuevo_sigue_funcionando_para_el_comprador_existente(self):
        c, _ = crear_negocio('tercero')
        crear_cuenta(c, 'Xavier en Tercero', '', 'xt@example.com', 'Clave-tienda-123')
        ruta = self.url_negocio('comprador_enlazar', c)
        self.assertEqual(self.cx.get(ruta).status_code, 200)
        self.cx.post(ruta, {'usuario': 'xt@example.com', 'password': 'Clave-tienda-123', 'acepto_enlace': 'on'})
        self.assertIsNotNone(enlace.vinculo_activo(self.x, c))
        venta = pedido(self.b)
        self.assertEqual(enlace.enlazar_desde_pedido(
            self.request_de(self.y, {'compartir_con_negocio': 'on'}), venta).estado, enlace.ENLAZADO)

    def test_sin_cuenta_no_hay_nada_que_ver_y_lleva_al_ingreso(self):
        visitante = Client()
        for nombre in ('comprador_cuenta', 'comprador_pedidos', 'comprador_descargar', 'comprador_eliminar'):
            self.assertRedirects(visitante.get(reverse(nombre)), reverse('comprador_ingresar'),
                                 fetch_redirect_response=False)

    def test_un_visitante_no_puede_registrarse_ni_verificar_un_alta_nueva(self):
        antes = Comprador.objects.count()
        visitante = Client()
        self.assertEqual(self.registrar(cliente=visitante, email='nuevo@example.com').status_code, 404)
        self.assertEqual(visitante.get(reverse('comprador_registro')).status_code, 404)
        self.assertEqual(Comprador.objects.count(), antes)
        self.assertEqual(len(mail.outbox), 0)
        # Un alta que quedó a medias antes del cierre tampoco se puede completar ni reenviar.
        pendiente = Comprador.objects.create(email='pend@example.com', nombre='Pend', password=make_password(CLAVE_COMPRADOR))
        sesion = visitante.session
        sesion['comprador_registro'] = {'email': 'pend@example.com', 'nombre': 'Pend', 'telefono': '',
                                        'password': make_password(CLAVE_COMPRADOR), 'terminos': VERSION_TEXTOS}
        sesion.save()
        for datos in ({'accion': 'verificar', 'codigo': '123456'}, {'accion': 'reenviar'}):
            self.assertEqual(visitante.post(reverse('comprador_verificar'), datos).status_code, 404)
        self.assertEqual(visitante.get(reverse('comprador_verificar')).status_code, 404)
        pendiente.refresh_from_db()
        self.assertFalse(pendiente.activo)
        self.assertEqual(len(mail.outbox), 0)

    def test_el_superadmin_ve_el_registro_como_vista_previa(self):
        self.entrar()
        self.assertContains(self.client.get(reverse('comprador_registro')), 'Vista previa')
