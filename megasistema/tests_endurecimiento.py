"""Mega sistema F6–F8, última tanda de endurecimiento (revisión nativa): evidencia de consentimiento, contraseñas sin
recortar, cuentas inactivas, límites por comprador, saludo del correo y constantes de límite.
"""
import json
from unittest import mock

from django.contrib.auth.hashers import check_password, is_password_usable
from django.core import mail
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from clientes import consentimientos as consentimientos_tienda
from clientes.cuentas import crear_cuenta
from clientes.models import CuentaCliente

from . import consentimientos, derechos, enlace, views_comprador, views_derechos
from .forms import EnlazarNegocioForm, IngresoCompradorForm, RegistroCompradorForm
from .models import Comprador, ConsentimientoComprador, VinculoComprador
from .tests import crear_negocio
from .tests_comprador import CLAVE_COMPRADOR
from .tests_derechos import DerechosBase, instantanea
from .tests_enlace import ENLACE, EnlaceBase, pedido

CLAVE_CON_ESPACIOS = '  Clave con espacios 77  '


# ── 1. Evidencia de consentimiento ──────────────────────────────────────────────────────────────────────────────

class EvidenciaDeConsentimientoTests(DerechosBase):
    def evidencia(self, vinculo):
        return {
            'vinculo': instantanea(VinculoComprador, pk=vinculo.pk),
            'consentimientos': instantanea(ConsentimientoComprador, vinculo=vinculo),
        }

    def test_borrar_el_negocio_conserva_vinculo_y_consentimiento_con_el_negocio_copiado(self):
        otorgado = ConsentimientoComprador.objects.get(vinculo=self.vx_b).otorgado_en
        creado = VinculoComprador.objects.get(pk=self.vx_b.pk).creado_en
        self.b.delete()  # el borrado legítimo del negocio NO se bloquea
        vinculo = VinculoComprador.objects.get(pk=self.vx_b.pk)
        self.assertIsNone(vinculo.empresa_id)
        self.assertIsNone(vinculo.cuenta_id)
        self.assertEqual((vinculo.empresa_nombre, vinculo.empresa_slug), ('Ferreteria', 'ferreteria'))
        self.assertEqual(vinculo.creado_en, creado)
        self.assertEqual(vinculo.comprador, self.x)
        consentimiento = ConsentimientoComprador.objects.get(vinculo=vinculo)
        self.assertEqual((consentimiento.finalidad, consentimiento.comprador), (ENLACE, self.x))
        self.assertEqual(consentimiento.otorgado_en, otorgado)
        self.assertEqual(consentimiento.version, consentimientos.VERSION_TEXTOS)
        # Al desaparecer el negocio el vínculo termina: queda constancia de cuándo.
        self.assertIsNotNone(vinculo.revocado_en)
        self.assertIsNotNone(consentimiento.revocado_en)

    def test_borrar_el_negocio_no_toca_al_otro_negocio_ni_a_otro_comprador(self):
        antes_a = self.evidencia(self.vx_a)
        antes_y = self.evidencia(self.vy_a)
        self.b.delete()
        self.assertEqual(self.evidencia(self.vx_a), antes_a)  # A/B
        self.assertEqual(self.evidencia(self.vy_a), antes_y)  # X/Y
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vx_a.pk).revocado_en)

    def test_borrar_solo_la_cuenta_del_negocio_conserva_la_evidencia(self):
        otorgado = ConsentimientoComprador.objects.get(vinculo=self.vx_a).otorgado_en
        CuentaCliente.objects.get(pk=self.vx_a.cuenta_id).delete()
        vinculo = VinculoComprador.objects.get(pk=self.vx_a.pk)
        self.assertIsNone(vinculo.cuenta_id)
        self.assertEqual(vinculo.empresa, self.a)  # el negocio sigue existiendo
        self.assertEqual((vinculo.empresa_nombre, vinculo.empresa_slug), ('Panaderia', 'panaderia'))
        self.assertIsNotNone(vinculo.revocado_en)
        consentimiento = ConsentimientoComprador.objects.get(vinculo=vinculo)
        self.assertEqual(consentimiento.otorgado_en, otorgado)
        self.assertIsNotNone(consentimiento.revocado_en)
        # La cuenta de Y en el mismo negocio y el vínculo de X con B no cambian.
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vy_a.pk).revocado_en)
        self.assertIsNone(VinculoComprador.objects.get(pk=self.vx_b.pk).revocado_en)

    def test_el_historial_de_consentimientos_no_se_puede_borrar_a_traves_del_vinculo(self):
        from django.db.models import ProtectedError
        with self.assertRaises(ProtectedError):
            VinculoComprador.objects.filter(pk=self.vx_a.pk).delete()
        self.assertTrue(ConsentimientoComprador.objects.filter(vinculo=self.vx_a).exists())

    def test_las_pantallas_siguen_funcionando_despues_de_borrar_el_negocio(self):
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11')
        self.b.delete()
        cuenta = self.cx.get(reverse('comprador_cuenta'))
        self.assertEqual(cuenta.status_code, 200)
        self.assertContains(cuenta, 'Panaderia')
        self.assertNotContains(cuenta, 'Ferreteria')
        self.assertContains(self.cx.get(reverse('comprador_pedidos')), '11.11')

    def test_la_descarga_incluye_la_evidencia_del_negocio_borrado(self):
        self.b.delete()
        datos = json.loads(self.cx.get(reverse('comprador_descargar')).content.decode('utf-8'))
        enlaces = {c['negocio']: c for c in datos['consentimientos'] if c['finalidad'] == ENLACE}
        self.assertEqual(set(enlaces), {'Panaderia', 'Ferreteria'})
        self.assertIsNotNone(enlaces['Ferreteria']['revocado_en'])
        self.assertIsNone(enlaces['Panaderia']['revocado_en'])
        self.assertEqual({v['negocio'] for v in datos['vinculos']}, {'Panaderia', 'Ferreteria'})

    def test_un_vinculo_huerfano_que_no_paso_por_el_cierre_no_rompe_nada(self):
        # Borrado "crudo" (sin señales): el vínculo queda vigente pero sin negocio ni cuenta.
        VinculoComprador.objects.filter(pk=self.vx_b.pk).update(empresa=None, cuenta=None)
        self.assertIsNone(enlace.vinculo_activo(self.x, self.b))
        self.assertEqual([v.pk for v in enlace.negocios_vinculados(self.x)], [self.vx_a.pk])
        for nombre in ('comprador_cuenta', 'comprador_pedidos', 'comprador_descargar'):
            self.assertEqual(self.cx.get(reverse(nombre)).status_code, 200, nombre)
        self.assertFalse(enlace.promociones_vigentes(VinculoComprador.objects.get(pk=self.vx_b.pk)))
        self.assertTrue(derechos.eliminar_cuenta(self.x))  # eliminar la cuenta global no se atasca
        self.assertFalse(VinculoComprador.objects.filter(comprador=self.x, revocado_en__isnull=True).exists())


# ── 2. Contraseñas sin recortar ─────────────────────────────────────────────────────────────────────────────────

class ContrasenasSinRecortarTests(EnlaceBase):
    def test_ningun_campo_de_contrasena_recorta_los_espacios_de_los_bordes(self):
        enlazar = EnlazarNegocioForm({'usuario': 'u', 'password': CLAVE_CON_ESPACIOS, 'acepto_enlace': 'on'})
        self.assertTrue(enlazar.is_valid())
        self.assertEqual(enlazar.cleaned_data['password'], CLAVE_CON_ESPACIOS)
        ingreso = IngresoCompradorForm({'email': 'a@example.com', 'password': CLAVE_CON_ESPACIOS})
        self.assertTrue(ingreso.is_valid())
        self.assertEqual(ingreso.cleaned_data['password'], CLAVE_CON_ESPACIOS)
        registro = RegistroCompradorForm({'nombre': 'Ana Pérez', 'email': 'a@example.com', 'telefono': '',
                                          'password': CLAVE_CON_ESPACIOS, 'password2': CLAVE_CON_ESPACIOS,
                                          'acepta_terminos': 'on'})
        self.assertTrue(registro.is_valid(), registro.errors)
        self.assertEqual(registro.cleaned_data['password'], CLAVE_CON_ESPACIOS)
        self.assertEqual(registro.cleaned_data['password2'], CLAVE_CON_ESPACIOS)

    def test_vincular_una_cuenta_cuya_contrasena_tiene_espacios_al_borde(self):
        crear_cuenta(self.a, 'Xavier en Panadería', '', 'xp@example.com', CLAVE_CON_ESPACIOS)
        cliente = self.entrar_como(self.x)
        ruta = reverse('comprador_enlazar', args=[self.a.slug])
        recortada = cliente.post(ruta, {'usuario': 'xp@example.com', 'password': CLAVE_CON_ESPACIOS.strip(),
                                        'acepto_enlace': 'on'})
        self.assertEqual(recortada.status_code, 200)  # sin los espacios NO es esa contraseña
        self.assertFalse(VinculoComprador.objects.exists())
        exacta = cliente.post(ruta, {'usuario': 'xp@example.com', 'password': CLAVE_CON_ESPACIOS,
                                     'acepto_enlace': 'on'})
        self.assertRedirects(exacta, reverse('comprador_pedidos'), fetch_redirect_response=False)
        self.assertEqual(VinculoComprador.objects.get().comprador, self.x)

    def test_registrarse_e_ingresar_con_una_contrasena_con_espacios_al_borde(self):
        nuevo = Client()
        self.registrar(cliente=nuevo, email='esp@example.com', password=CLAVE_CON_ESPACIOS,
                       password2=CLAVE_CON_ESPACIOS)
        self.verificar(self.codigo_enviado(), cliente=nuevo)
        comprador = Comprador.objects.get(email='esp@example.com')
        self.assertTrue(check_password(CLAVE_CON_ESPACIOS, comprador.password))
        self.assertFalse(check_password(CLAVE_CON_ESPACIOS.strip(), comprador.password))
        self.assertEqual(self.ingresar(email='esp@example.com', password=CLAVE_CON_ESPACIOS,
                                       cliente=Client()).status_code, 302)
        self.assertEqual(self.ingresar(email='esp@example.com', password=CLAVE_CON_ESPACIOS.strip(),
                                       cliente=Client()).status_code, 200)


# ── 3. Una cuenta inactiva no se reactiva ni liga pedidos ───────────────────────────────────────────────────────

class CuentaInactivaTests(EnlaceBase):
    def desactivar(self, cuenta):
        CuentaCliente.objects.filter(pk=cuenta.pk).update(activa=False)

    def test_ya_vinculado_con_cuenta_inactiva_no_liga_el_pedido(self):
        vinculo = self.vincular(self.x, self.a)
        self.desactivar(vinculo.cuenta)
        for acepto in (True, False):
            venta = pedido(self.a)
            resultado = self.enlazar(self.x, self.a, venta=venta, acepto=acepto)
            self.assertEqual(resultado.estado, enlace.CUENTA_INACTIVA)
            self.assertFalse(resultado.ok)
            venta.refresh_from_db()
            self.assertIsNone(venta.cuenta_cliente_id)
        self.assertEqual(self.conteos()[:3], (1, 1, 1))

    def test_la_reactivacion_de_un_vinculo_revocado_no_usa_una_cuenta_inactiva(self):
        vinculo = self.vincular(self.x, self.a)
        VinculoComprador.objects.filter(pk=vinculo.pk).update(revocado_en=timezone.now())
        consentimientos.revocar(self.x, ENLACE, vinculo=vinculo)
        self.desactivar(vinculo.cuenta)
        antes = (instantanea(VinculoComprador), instantanea(ConsentimientoComprador))
        venta = pedido(self.a)
        resultado = self.enlazar(self.x, self.a, venta=venta)
        self.assertEqual(resultado.estado, enlace.CUENTA_INACTIVA)
        self.assertEqual((instantanea(VinculoComprador), instantanea(ConsentimientoComprador)), antes)
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente_id)

    def test_el_gancho_con_cuenta_inactiva_no_rompe_y_no_liga(self):
        vinculo = self.vincular(self.x, self.a)
        self.desactivar(vinculo.cuenta)
        venta = pedido(self.a)
        request = RequestFactory().post('/x/', {'compartir_con_negocio': 'on'})
        request.session = {'comprador_id': self.x.pk}
        self.assertEqual(enlace.enlazar_desde_pedido(request, venta).estado, enlace.CUENTA_INACTIVA)
        self.assertIsNone(venta.cuenta_cliente_id)

    def test_con_la_cuenta_activa_todo_sigue_igual(self):
        vinculo = self.vincular(self.x, self.a)
        venta = pedido(self.a)
        self.assertEqual(self.enlazar(self.x, self.a, venta=venta).estado, enlace.YA_VINCULADO)
        venta.refresh_from_db()
        self.assertEqual(venta.cuenta_cliente_id, vinculo.cuenta_id)

    def test_enlazar_credenciales_con_una_cuenta_inactiva_se_rechaza(self):
        cuenta = crear_cuenta(self.a, 'Inactiva', '', 'inact@example.com', 'Clave-tienda-123')
        self.desactivar(cuenta)
        resultado = enlace.enlazar_cuenta_existente(self.x, self.a, 'inact@example.com', 'Clave-tienda-123', True)
        self.assertEqual(resultado.estado, enlace.RECHAZADO)
        self.assertFalse(VinculoComprador.objects.exists())


# ── 4. Límite por comprador: sin sesión, por IP ─────────────────────────────────────────────────────────────────

class LimitePorCompradorTests(EnlaceBase):
    def peticion(self, ip, comprador_id=None):
        request = RequestFactory().post('/x/', REMOTE_ADDR=ip)
        request.session = {'comprador_id': comprador_id} if comprador_id else {}
        return request

    def test_la_clave_es_el_comprador_si_hay_sesion_y_la_ip_si_no(self):
        clave = views_comprador.clave_del_comprador
        self.assertEqual(clave('g', self.peticion('10.0.0.1', self.x.pk)), str(self.x.pk))
        self.assertEqual(clave('g', self.peticion('10.0.0.2', self.x.pk)), str(self.x.pk))
        anonimo_1, anonimo_2 = clave('g', self.peticion('10.0.0.1')), clave('g', self.peticion('10.0.0.2'))
        self.assertNotEqual(anonimo_1, anonimo_2)
        self.assertEqual(anonimo_1, clave('g', self.peticion('10.0.0.1')))
        self.assertNotEqual(anonimo_1, 'anonimo')
        self.assertNotEqual(anonimo_1, str(self.x.pk))

    def test_visitantes_anonimos_no_se_bloquean_entre_si(self):
        ruta = reverse('comprador_enlazar', args=[self.a.slug])
        for ip in ('10.9.0.1', '10.9.0.2', '10.9.0.3'):
            visitante = Client()
            for _ in range(8):  # cada IP queda bajo su límite de 10 por minuto
                self.assertEqual(visitante.post(ruta, {}, REMOTE_ADDR=ip).status_code, 302)
        otro = Client()
        self.assertEqual(otro.post(ruta, {}, REMOTE_ADDR='10.9.0.4').status_code, 302)  # no 429

    def test_el_limite_de_un_comprador_con_sesion_sigue_valiendo_aunque_cambie_de_ip(self):
        cliente = self.entrar_como(self.x)
        ruta = reverse('comprador_enlazar', args=[self.a.slug])
        for i in range(20):
            self.assertEqual(cliente.post(ruta, {'usuario': 'x', 'password': 'y'}, REMOTE_ADDR=f'10.8.0.{i + 1}').status_code, 200)
        self.assertEqual(cliente.post(ruta, {}, REMOTE_ADDR='10.8.1.1').status_code, 429)


# ── 5. Saludo genérico en el correo de verificación ─────────────────────────────────────────────────────────────

class SaludoDelCorreoTests(EnlaceBase):
    def test_el_correo_no_usa_el_nombre_que_escribio_quien_se_registra(self):
        self.registrar(email='nuevo@example.com', nombre='Soporte Banco <b>Urgente</b>')
        mensaje = mail.outbox[-1]
        html = ''.join(contenido for contenido, tipo in mensaje.alternatives if tipo == 'text/html')
        for texto in (mensaje.subject, mensaje.body, html):
            self.assertNotIn('Soporte', texto)
            self.assertNotIn('Urgente', texto)
        self.assertIn('Hola comprador', mensaje.body)
        self.assertRegex(mensaje.subject, r'\d{6}')

    def test_el_reenvio_tambien_es_generico(self):
        self.registrar(email='nuevo@example.com', nombre='Nombre Falso')
        from django.core.cache import caches
        caches['ratelimit'].clear()
        self.client.post(reverse('comprador_verificar'), {'accion': 'reenviar'})
        self.assertEqual(len(mail.outbox), 2)
        for mensaje in mail.outbox:
            self.assertNotIn('Nombre Falso', mensaje.body)
            self.assertIn('Hola comprador', mensaje.body)


# ── 6. Constante propia del límite de eliminar ──────────────────────────────────────────────────────────────────

class LimiteDeEliminarTests(DerechosBase):
    def test_eliminar_tiene_su_propia_constante_de_limite_por_comprador(self):
        self.assertTrue(hasattr(views_derechos, 'LIMITE_ELIMINAR_POR_COMPRADOR'))
        self.assertEqual(views_derechos.LIMITE_ELIMINAR_POR_COMPRADOR, '20/h')
        self.assertFalse(hasattr(views_derechos, 'LIMITE_ENLACES_POR_COMPRADOR'))  # ya no se toma prestada la de enlazar


class MigracionDeLaCopiaTests(EnlaceBase):
    def test_la_migracion_llena_la_copia_de_los_vinculos_que_ya_existian(self):
        import importlib
        from django.apps import apps
        migracion = importlib.import_module('megasistema.migrations.0006_evidencia_de_consentimiento')
        vinculo = self.vincular(self.x, self.a)
        VinculoComprador.objects.filter(pk=vinculo.pk).update(empresa_nombre='', empresa_slug='')
        migracion.copiar_el_negocio_en_los_vinculos(apps, None)
        vinculo.refresh_from_db()
        self.assertEqual((vinculo.empresa_nombre, vinculo.empresa_slug), ('Panaderia', 'panaderia'))
