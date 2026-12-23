"""Mega sistema T9 / F7 (S11 de odd/tasks/mega-m1.md): vínculo del comprador con la CuentaCliente de cada negocio.

Todo se prueba por los servicios públicos de `megasistema.enlace` y por el cliente de pruebas. Aislamiento A/B
(negocios) y X/Y (compradores) obligatorio; `clientes.Cliente` global nunca se crea por culpa del enlace.
"""
import re
from datetime import timedelta
from decimal import Decimal
from itertools import count
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.core.cache import caches
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.template import Context, Template
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from clientes.models import Cliente, CuentaCliente
from ventas.models import Venta

from . import activacion, consentimientos, enlace
from .consentimientos import VERSION_TEXTOS
from .models import Comprador, ConsentimientoComprador, VinculoComprador
from .tests import crear_negocio
from .tests_comprador import CLAVE_COMPRADOR, CompradorBase

AVISO = 'Se compartirá tu nombre, correo y teléfono con {} para tu pedido.'
MSG_FALLO = 'No pudimos enlazar tu cuenta con esos datos. Revisa los datos con los que ingresas a ese negocio.'
MSG_SIN_CASILLA = 'Marca la casilla para vincular tu cuenta con este negocio.'
CLAVE_TIENDA = 'Clave-tienda-123'
ENLACE = ConsentimientoComprador.ENLACE_NEGOCIO
_serie = count(1)


def pedido(empresa, cuenta=None, estado='pendiente_pago', total='12.50', canal='tienda', nombre='Cliente Anónimo'):
    """Pedido de prueba (el `Cliente` de la ficha es solo el requisito del modelo de ventas; el enlace no lo toca)."""
    n = next(_serie)
    ficha = Cliente.objects.create(nombre=nombre, ruc_cedula=f'Q{n:08d}', email=f'ficha{n}@example.com')
    return Venta.objects.create(empresa=empresa, cliente=ficha, cuenta_cliente=cuenta, estado=estado, canal=canal,
                                total=Decimal(total), nombre_cliente=nombre, telefono_contacto='0990000000',
                                ruc_cliente='0102030405')


class EnlaceBase(CompradorBase):
    """Negocios A (panaderia) y B (ferreteria); compradores X e Y activos; registro de compradores abierto."""

    def setUp(self):
        super().setUp()
        self.abrir_registro()
        self.a = self.empresa
        self.b, _ = crear_negocio('ferreteria')
        self.x = self.crear_activo('x@example.com', 'Xavier Xu', telefono='0991111111')
        self.y = self.crear_activo('y@example.com', 'Yolanda Yu', telefono='0992222222')

    def entrar_como(self, comprador, password=CLAVE_COMPRADOR):
        cliente = Client()
        respuesta = self.ingresar(email=comprador.email, password=password, cliente=cliente)
        self.assertEqual(respuesta.status_code, 302)
        return cliente

    def enlazar(self, comprador, empresa, venta=None, acepto=True):
        return enlace.enlazar_en_pedido(comprador, empresa, acepto, venta=venta)

    def vincular(self, comprador, empresa):
        resultado = self.enlazar(comprador, empresa)
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        return resultado.vinculo

    def conteos(self):
        return (CuentaCliente.objects.count(), VinculoComprador.objects.count(),
                ConsentimientoComprador.objects.filter(finalidad=ENLACE).count(), Cliente.objects.count())

    def request_de(self, comprador, post=None, ):
        request = RequestFactory().post('/x/', post or {})
        request.session = {'comprador_id': comprador.pk} if comprador else {}
        return request


# ── Modelo ──────────────────────────────────────────────────────────────────────────────────────────────────────

class ModeloVinculoTests(EnlaceBase):
    def cuenta(self, empresa, email='c@example.com'):
        return crear_cuenta(empresa, 'Cuenta', '0990000000', email, None)

    def test_la_empresa_se_copia_de_la_cuenta_y_no_puede_discrepar(self):
        cuenta = self.cuenta(self.a)
        vinculo = VinculoComprador.objects.create(comprador=self.x, cuenta=cuenta, empresa=self.b)
        vinculo.refresh_from_db()
        self.assertEqual(vinculo.empresa_id, self.a.pk)
        self.assertIsNone(vinculo.revocado_en)
        self.assertLess(timezone.now() - vinculo.creado_en, timedelta(minutes=1))

    def test_una_cuenta_solo_se_vincula_a_un_comprador(self):
        cuenta = self.cuenta(self.a)
        VinculoComprador.objects.create(comprador=self.x, cuenta=cuenta)
        with self.assertRaises(IntegrityError), transaction.atomic():
            VinculoComprador.objects.create(comprador=self.y, cuenta=cuenta)

    def test_un_comprador_tiene_un_solo_vinculo_vigente_por_negocio(self):
        VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a, 'c1@example.com'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a, 'c2@example.com'))
        # En otro negocio sí puede, y otro comprador también en el mismo.
        VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.b, 'c3@example.com'))
        VinculoComprador.objects.create(comprador=self.y, cuenta=self.cuenta(self.a, 'c4@example.com'))

    def test_revocado_el_vinculo_se_puede_crear_otro_en_ese_negocio(self):
        primero = VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a, 'c1@example.com'))
        VinculoComprador.objects.filter(pk=primero.pk).update(revocado_en=timezone.now())
        VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a, 'c2@example.com'))
        self.assertEqual(VinculoComprador.objects.filter(comprador=self.x, empresa=self.a).count(), 2)

    def test_un_comprador_con_vinculos_no_se_puede_borrar(self):
        VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a))
        with self.assertRaises(ProtectedError):
            self.x.delete()

    def test_el_vinculo_guarda_una_copia_del_nombre_y_la_direccion_del_negocio(self):
        vinculo = self.vincular(self.x, self.a)
        vinculo.refresh_from_db()
        self.assertEqual((vinculo.empresa_nombre, vinculo.empresa_slug), ('Panaderia', 'panaderia'))
        self.a.nombre = 'Panadería Renombrada'
        self.a.save(update_fields=['nombre'])
        vinculo.refresh_from_db()
        self.assertEqual(vinculo.empresa_nombre, 'Panaderia')  # la copia es de cuando se otorgó el consentimiento

    def test_el_consentimiento_de_enlace_pide_vinculo_y_el_de_terminos_no_lo_lleva(self):
        vinculo = VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a))
        with self.assertRaises(ValueError):
            consentimientos.otorgar(self.x, ENLACE)
        with self.assertRaises(ValueError):
            consentimientos.otorgar(self.x, 'terminos_plataforma', vinculo=vinculo)
        fila = consentimientos.otorgar(self.x, ENLACE, vinculo=vinculo)
        self.assertEqual((fila.finalidad, fila.version, fila.vinculo), (ENLACE, VERSION_TEXTOS, vinculo))
        self.assertEqual(consentimientos.otorgar(self.x, ENLACE, vinculo=vinculo).pk, fila.pk)
        self.assertTrue(consentimientos.vigente(self.x, ENLACE, vinculo=vinculo))
        self.assertFalse(consentimientos.vigente(self.x, ENLACE))  # sin vínculo no hay consentimiento de enlace

    def test_un_comprador_puede_tener_un_consentimiento_de_enlace_vigente_por_vinculo(self):
        va = VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a, 'c1@example.com'))
        vb = VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.b, 'c2@example.com'))
        consentimientos.otorgar(self.x, ENLACE, vinculo=va)
        consentimientos.otorgar(self.x, ENLACE, vinculo=vb)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ConsentimientoComprador.objects.create(comprador=self.x, finalidad=ENLACE, version='x', vinculo=va)
        # La regla de los términos de la plataforma sigue igual.
        consentimientos.otorgar(self.x, 'terminos_plataforma')
        with self.assertRaises(IntegrityError), transaction.atomic():
            ConsentimientoComprador.objects.create(comprador=self.x, finalidad='terminos_plataforma', version='x')

    def test_revocar_un_enlace_afecta_solo_a_ese_vinculo(self):
        va = VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.a, 'c1@example.com'))
        vb = VinculoComprador.objects.create(comprador=self.x, cuenta=self.cuenta(self.b, 'c2@example.com'))
        consentimientos.otorgar(self.x, ENLACE, vinculo=va)
        consentimientos.otorgar(self.x, ENLACE, vinculo=vb)
        self.assertTrue(consentimientos.revocar(self.x, ENLACE, vinculo=va))
        self.assertFalse(consentimientos.vigente(self.x, ENLACE, vinculo=va))
        self.assertTrue(consentimientos.vigente(self.x, ENLACE, vinculo=vb))


# ── enlazar_en_pedido ───────────────────────────────────────────────────────────────────────────────────────────

class EnlazarEnPedidoTests(EnlaceBase):
    def test_sin_casilla_no_se_crea_nada_y_el_pedido_sigue_como_invitado(self):
        venta = pedido(self.a)
        antes = self.conteos()
        resultado = self.enlazar(self.x, self.a, venta=venta, acepto=False)
        self.assertEqual(resultado.estado, enlace.SIN_CONSENTIMIENTO)
        self.assertFalse(resultado.ok)
        self.assertEqual(self.conteos(), antes)
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente_id)

    def test_la_casilla_solo_vale_si_es_exactamente_verdadera(self):
        antes = self.conteos()
        for valor in (None, 0, '', 'on', 'true', 1):
            resultado = enlace.enlazar_en_pedido(self.x, self.a, valor)
            self.assertEqual(resultado.estado, enlace.SIN_CONSENTIMIENTO, valor)
        self.assertEqual(self.conteos(), antes)

    def test_con_casilla_crea_la_cuenta_del_negocio_el_vinculo_y_el_consentimiento(self):
        venta = pedido(self.a)
        resultado = self.enlazar(self.x, self.a, venta=venta)
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        self.assertTrue(resultado.ok)
        vinculo = VinculoComprador.objects.get()
        self.assertEqual((vinculo.comprador, vinculo.empresa), (self.x, self.a))
        self.assertIsNone(vinculo.revocado_en)
        cuenta = vinculo.cuenta
        self.assertEqual(resultado.vinculo, vinculo)
        self.assertEqual(resultado.cuenta, cuenta)
        self.assertEqual(cuenta.empresa, self.a)
        consentimiento = ConsentimientoComprador.objects.get(finalidad=ENLACE)
        self.assertEqual((consentimiento.comprador, consentimiento.vinculo), (self.x, vinculo))
        self.assertEqual(consentimiento.version, VERSION_TEXTOS)
        self.assertIsNone(consentimiento.revocado_en)
        self.assertLess(timezone.now() - consentimiento.otorgado_en, timedelta(minutes=1))
        venta.refresh_from_db()
        self.assertEqual(venta.cuenta_cliente_id, cuenta.pk)

    def test_solo_se_copian_nombre_correo_y_telefono(self):
        Comprador.objects.filter(pk=self.x.pk).update(telefono='0991111111')
        self.x.refresh_from_db()
        cuenta = self.enlazar(self.x, self.a).cuenta
        cuenta.refresh_from_db()
        self.assertEqual((cuenta.nombre, cuenta.email, cuenta.telefono), ('Xavier Xu', 'x@example.com', '0991111111'))
        # Nada más del comprador viaja a la cuenta del negocio.
        self.assertEqual(cuenta.cedula, '')
        self.assertIsNone(cuenta.cliente_id)
        self.assertFalse(cuenta.tiene_contrasena)
        self.assertNotEqual(cuenta.password, self.x.password)
        self.assertEqual((cuenta.codigo_activacion, cuenta.codigo_referido, cuenta.huella_dispositivo,
                          cuenta.codigo_verificacion), ('', '', '', ''))
        self.assertEqual(cuenta.origen, 'tienda')
        self.assertTrue(cuenta.activa)
        self.assertFalse(cuenta.pendiente_verificacion)
        self.assertIsNotNone(cuenta.email_verificado_en)  # el correo ya lo verificó el comprador
        self.assertIsNone(cuenta.ultimo_ingreso)

    def test_un_telefono_mas_largo_que_el_de_la_cuenta_se_recorta(self):
        Comprador.objects.filter(pk=self.x.pk).update(telefono='1' * 30)
        self.x.refresh_from_db()
        self.assertEqual(self.enlazar(self.x, self.a).cuenta.telefono, '1' * 25)

    def test_nunca_crea_ni_toca_clientes_globales(self):
        venta = pedido(self.a)  # su ficha de Cliente es el requisito del modelo de ventas, no del enlace
        antes = Cliente.objects.count()
        self.enlazar(self.x, self.a, venta=venta)
        self.enlazar(self.x, self.b)
        self.assertEqual(Cliente.objects.count(), antes)
        self.assertFalse(Cliente.objects.filter(email='x@example.com').exists())
        self.assertFalse(Cliente.objects.filter(nombre='Xavier Xu').exists())

    def test_sin_venta_tambien_enlaza(self):
        self.assertEqual(self.enlazar(self.x, self.a).estado, enlace.ENLAZADO)

    def test_con_una_cuenta_del_negocio_con_el_mismo_correo_no_se_enlaza_sola(self):
        existente = crear_cuenta(self.a, 'Otra Persona', '0980000000', 'X@Example.com', CLAVE_TIENDA)
        venta = pedido(self.a)
        antes = self.conteos()
        resultado = self.enlazar(self.x, self.a, venta=venta)
        self.assertEqual(resultado.estado, enlace.REQUIERE_CREDENCIALES)
        self.assertFalse(resultado.ok)
        self.assertEqual(resultado.url_credenciales, reverse('comprador_enlazar', args=[self.a.slug]))
        self.assertEqual(self.conteos(), antes)
        existente.refresh_from_db()
        self.assertEqual((existente.nombre, existente.telefono), ('Otra Persona', '0980000000'))
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente_id)

    def test_una_cuenta_creada_en_caja_o_inactiva_con_ese_correo_tampoco_se_enlaza_sola(self):
        crear_cuenta(self.a, 'Caja', '', 'x@example.com', None)
        CuentaCliente.objects.update(activa=False)
        antes = self.conteos()
        self.assertEqual(self.enlazar(self.x, self.a).estado, enlace.REQUIERE_CREDENCIALES)
        self.assertEqual(self.conteos(), antes)

    def test_repetir_es_idempotente_y_el_segundo_pedido_tambien_se_liga(self):
        primero = self.enlazar(self.x, self.a, venta=pedido(self.a))
        segunda = pedido(self.a)
        resultado = self.enlazar(self.x, self.a, venta=segunda)
        self.assertEqual(resultado.estado, enlace.YA_VINCULADO)
        self.assertTrue(resultado.ok)
        self.assertEqual(resultado.vinculo, primero.vinculo)
        self.assertEqual(self.conteos()[:3], (1, 1, 1))
        segunda.refresh_from_db()
        self.assertEqual(segunda.cuenta_cliente_id, primero.cuenta.pk)

    def test_ya_vinculado_el_pedido_se_liga_aunque_no_se_vuelva_a_marcar(self):
        primero = self.enlazar(self.x, self.a)
        venta = pedido(self.a)
        resultado = self.enlazar(self.x, self.a, venta=venta, acepto=False)
        self.assertEqual(resultado.estado, enlace.YA_VINCULADO)
        venta.refresh_from_db()
        self.assertEqual(venta.cuenta_cliente_id, primero.cuenta.pk)

    def test_no_se_pisa_un_pedido_que_ya_tiene_cuenta_ni_uno_de_otro_negocio(self):
        otra = crear_cuenta(self.a, 'Dueña del pedido', '', 'dueña@example.com', CLAVE_TIENDA)
        con_cuenta = pedido(self.a, cuenta=otra)
        de_b = pedido(self.b)
        mostrador = pedido(self.a, canal='mostrador')
        for venta in (con_cuenta, de_b, mostrador):
            self.enlazar(self.x, self.a, venta=venta)
            venta.refresh_from_db()
        self.assertEqual(con_cuenta.cuenta_cliente_id, otra.pk)
        self.assertIsNone(de_b.cuenta_cliente_id)
        self.assertIsNone(mostrador.cuenta_cliente_id)

    def test_aislamiento_a_b_la_cuenta_de_a_no_existe_en_b(self):
        cuenta_a = self.enlazar(self.x, self.a).cuenta
        self.assertEqual(cuenta_a.empresa, self.a)
        self.assertFalse(CuentaCliente.objects.filter(empresa=self.b).exists())
        self.assertIsNone(enlace.vinculo_activo(self.x, self.b))
        self.assertEqual(enlace.vinculo_activo(self.x, self.a).cuenta, cuenta_a)
        # Enlazar en B crea OTRA cuenta, de B; la de A no cambia de negocio.
        cuenta_b = self.enlazar(self.x, self.b).cuenta
        self.assertNotEqual(cuenta_a.pk, cuenta_b.pk)
        self.assertEqual(set(CuentaCliente.objects.filter(empresa=self.b)), {cuenta_b})
        self.assertEqual(set(CuentaCliente.objects.filter(empresa=self.a)), {cuenta_a})

    def test_un_negocio_sin_tienda_abierta_no_recibe_enlaces(self):
        cerrada, _ = crear_negocio('cerrada', suscripcion=False)
        antes = self.conteos()
        resultado = self.enlazar(self.x, cerrada)
        self.assertEqual(resultado.estado, enlace.NO_DISPONIBLE)
        self.assertEqual(self.conteos(), antes)

    def test_un_comprador_sin_cuenta_activa_no_enlaza(self):
        pendiente = Comprador.objects.create(email='p@example.com', nombre='P', password=make_password(CLAVE_COMPRADOR))
        eliminado = self.crear_activo('e@example.com')
        Comprador.objects.filter(pk=eliminado.pk).update(activo=False, eliminado_en=timezone.now())
        eliminado.refresh_from_db()
        antes = self.conteos()
        for comprador in (pendiente, eliminado):
            self.assertEqual(self.enlazar(comprador, self.a).estado, enlace.RECHAZADO)
        self.assertEqual(self.conteos(), antes)

    def test_un_vinculo_revocado_se_reactiva_con_la_misma_cuenta_y_un_consentimiento_nuevo(self):
        primero = self.enlazar(self.x, self.a)
        VinculoComprador.objects.filter(pk=primero.vinculo.pk).update(revocado_en=timezone.now())
        consentimientos.revocar(self.x, ENLACE, vinculo=primero.vinculo)
        self.assertIsNone(enlace.vinculo_activo(self.x, self.a))
        # Sin casilla no se reactiva.
        self.assertEqual(self.enlazar(self.x, self.a, acepto=False).estado, enlace.SIN_CONSENTIMIENTO)
        self.assertIsNone(enlace.vinculo_activo(self.x, self.a))
        # Con casilla vuelve el mismo vínculo y la misma cuenta (no queda en el limbo con una clave inutilizable).
        resultado = self.enlazar(self.x, self.a)
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        self.assertEqual(resultado.vinculo.pk, primero.vinculo.pk)
        self.assertEqual(resultado.cuenta.pk, primero.cuenta.pk)
        self.assertEqual(CuentaCliente.objects.count(), 1)
        self.assertEqual(VinculoComprador.objects.count(), 1)
        self.assertIsNone(VinculoComprador.objects.get().revocado_en)
        filas = ConsentimientoComprador.objects.filter(finalidad=ENLACE).order_by('id')
        self.assertEqual([f.revocado_en is None for f in filas], [False, True])

    def test_una_cuenta_vinculada_a_otro_comprador_nunca_se_reutiliza(self):
        crear_cuenta(self.a, 'Y en A', '', 'x@example.com', None)  # mismo correo que X, pero ya es de Y
        cuenta = CuentaCliente.objects.get()
        VinculoComprador.objects.create(comprador=self.y, cuenta=cuenta)
        antes = self.conteos()
        resultado = self.enlazar(self.x, self.a)
        self.assertEqual(resultado.estado, enlace.REQUIERE_CREDENCIALES)
        self.assertEqual(self.conteos(), antes)

    def test_si_algo_falla_a_mitad_no_queda_nada_a_medias(self):
        antes = self.conteos()
        with mock.patch('megasistema.enlace.consentimientos.otorgar', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                self.enlazar(self.x, self.a)
        self.assertEqual(self.conteos(), antes)


# ── enlazar_cuenta_existente ────────────────────────────────────────────────────────────────────────────────────

class EnlazarCuentaExistenteTests(EnlaceBase):
    def setUp(self):
        super().setUp()
        self.cuenta_a = crear_cuenta(self.a, 'Xavier en Panadería', '0981112233', 'xavier.panaderia@example.com',
                                     CLAVE_TIENDA, cedula='0102030405')

    def enlazar_existente(self, comprador=None, empresa=None, usuario='xavier.panaderia@example.com',
                          password=CLAVE_TIENDA, acepto=True):
        return enlace.enlazar_cuenta_existente(comprador or self.x, empresa or self.a, usuario, password, acepto)

    def test_con_las_credenciales_del_negocio_crea_el_vinculo_y_el_consentimiento(self):
        resultado = self.enlazar_existente()
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        vinculo = VinculoComprador.objects.get()
        self.assertEqual((vinculo.comprador, vinculo.cuenta, vinculo.empresa), (self.x, self.cuenta_a, self.a))
        consentimiento = ConsentimientoComprador.objects.get(finalidad=ENLACE)
        self.assertEqual((consentimiento.vinculo, consentimiento.version), (vinculo, VERSION_TEXTOS))
        self.assertEqual(CuentaCliente.objects.count(), 1)

    def test_tambien_vale_la_cedula_como_usuario(self):
        self.assertEqual(self.enlazar_existente(usuario='0102030405').estado, enlace.ENLAZADO)

    def test_no_cambia_ni_copia_datos_en_ninguno_de_los_dos_lados(self):
        antes_comprador = Comprador.objects.values().get(pk=self.x.pk)
        self.enlazar_existente()
        self.cuenta_a.refresh_from_db()
        self.assertEqual((self.cuenta_a.nombre, self.cuenta_a.telefono, self.cuenta_a.email),
                         ('Xavier en Panadería', '0981112233', 'xavier.panaderia@example.com'))
        self.assertEqual(Comprador.objects.values().get(pk=self.x.pk), antes_comprador)

    def test_el_pedido_anterior_de_esa_cuenta_queda_en_mis_pedidos_sin_tocarlo(self):
        venta = pedido(self.a, cuenta=self.cuenta_a)
        self.enlazar_existente()
        venta.refresh_from_db()
        self.assertEqual(venta.cuenta_cliente_id, self.cuenta_a.pk)

    def test_credenciales_incorrectas_no_enlazan_y_dan_el_mismo_mensaje(self):
        y_en_a = crear_cuenta(self.a, 'Otra', '', 'otra@example.com', CLAVE_TIENDA)
        sin_clave = crear_cuenta(self.a, 'Caja', '', 'caja@example.com', None)
        inactiva = crear_cuenta(self.a, 'Inactiva', '', 'inactiva@example.com', CLAVE_TIENDA)
        CuentaCliente.objects.filter(pk=inactiva.pk).update(activa=False)
        antes = self.conteos()
        casos = [
            ('xavier.panaderia@example.com', 'clave-equivocada-1'),   # correo bien, clave mal
            ('noexiste@example.com', CLAVE_TIENDA),                   # el usuario no existe
            ('0999999999', CLAVE_TIENDA),                              # cédula que no existe
            ('caja@example.com', 'cualquiera'),                        # cuenta sin contraseña propia
            ('inactiva@example.com', CLAVE_TIENDA),                    # cuenta desactivada
            ('', ''),
        ]
        mensajes = set()
        for usuario, clave in casos:
            resultado = self.enlazar_existente(usuario=usuario, password=clave)
            self.assertEqual(resultado.estado, enlace.RECHAZADO, usuario)
            mensajes.add(resultado.mensaje)
        self.assertEqual(mensajes, {MSG_FALLO})
        self.assertEqual(self.conteos(), antes)
        self.assertIsNotNone(y_en_a)
        self.assertIsNotNone(sin_clave)

    def test_las_credenciales_de_otro_negocio_no_sirven(self):
        crear_cuenta(self.b, 'Xavier en Ferretería', '', 'xavier.ferreteria@example.com', CLAVE_TIENDA)
        antes = self.conteos()
        resultado = self.enlazar_existente(usuario='xavier.ferreteria@example.com')  # se intenta en A
        self.assertEqual((resultado.estado, resultado.mensaje), (enlace.RECHAZADO, MSG_FALLO))
        self.assertEqual(self.conteos(), antes)
        # Y las de A tampoco abren B.
        resultado = self.enlazar_existente(empresa=self.b)
        self.assertEqual((resultado.estado, resultado.mensaje), (enlace.RECHAZADO, MSG_FALLO))
        self.assertEqual(self.conteos(), antes)

    def test_sin_la_casilla_no_se_enlaza_aunque_las_credenciales_sean_correctas(self):
        antes = self.conteos()
        resultado = self.enlazar_existente(acepto=False)
        self.assertEqual(resultado.estado, enlace.SIN_CONSENTIMIENTO)
        self.assertEqual(resultado.mensaje, MSG_SIN_CASILLA)
        self.assertEqual(self.conteos(), antes)

    def test_una_cuenta_ya_vinculada_a_otro_comprador_se_rechaza_igual_que_una_clave_mala(self):
        VinculoComprador.objects.create(comprador=self.y, cuenta=self.cuenta_a)
        antes = self.conteos()
        resultado = self.enlazar_existente(comprador=self.x)
        self.assertEqual((resultado.estado, resultado.mensaje), (enlace.RECHAZADO, MSG_FALLO))
        self.assertEqual(self.conteos(), antes)
        self.assertEqual(VinculoComprador.objects.get().comprador, self.y)

    def test_una_cuenta_cuyo_vinculo_revocado_era_de_otro_comprador_tampoco_pasa_a_x(self):
        otro = VinculoComprador.objects.create(comprador=self.y, cuenta=self.cuenta_a,
                                               revocado_en=timezone.now())
        resultado = self.enlazar_existente(comprador=self.x)
        self.assertEqual((resultado.estado, resultado.mensaje), (enlace.RECHAZADO, MSG_FALLO))
        otro.refresh_from_db()
        self.assertEqual(otro.comprador, self.y)

    def test_si_ya_estaba_vinculado_a_esa_cuenta_lo_dice_sin_duplicar(self):
        self.enlazar_existente()
        resultado = self.enlazar_existente()
        self.assertEqual(resultado.estado, enlace.YA_VINCULADO)
        self.assertEqual(self.conteos()[1:3], (1, 1))

    def test_si_el_comprador_ya_tiene_otra_cuenta_vinculada_en_ese_negocio_se_rechaza(self):
        self.enlazar(self.x, self.a)  # cuenta creada por el enlace del pedido
        resultado = self.enlazar_existente()
        self.assertEqual((resultado.estado, resultado.mensaje), (enlace.RECHAZADO, MSG_FALLO))
        self.assertEqual(VinculoComprador.objects.count(), 1)

    def test_un_negocio_sin_tienda_abierta_se_rechaza(self):
        cerrada, _ = crear_negocio('cerrada', suscripcion=False)
        crear_cuenta(cerrada, 'Z', '', 'z@example.com', CLAVE_TIENDA)
        resultado = self.enlazar_existente(empresa=cerrada, usuario='z@example.com')
        self.assertEqual(resultado.estado, enlace.NO_DISPONIBLE)
        self.assertFalse(VinculoComprador.objects.exists())

    def test_el_enlace_es_reactivable_con_credenciales_si_estaba_revocado(self):
        primero = self.enlazar_existente().vinculo
        VinculoComprador.objects.filter(pk=primero.pk).update(revocado_en=timezone.now())
        consentimientos.revocar(self.x, ENLACE, vinculo=primero)
        resultado = self.enlazar_existente()
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        self.assertEqual(resultado.vinculo.pk, primero.pk)
        self.assertIsNone(VinculoComprador.objects.get().revocado_en)
        self.assertEqual(ConsentimientoComprador.objects.filter(finalidad=ENLACE).count(), 2)

    def test_nunca_crea_clientes_globales(self):
        antes = Cliente.objects.count()
        self.enlazar_existente()
        self.enlazar_existente(password='mala')
        self.assertEqual(Cliente.objects.count(), antes)


# ── Pantalla /explorar/cuenta/negocios/<slug>/enlazar/ ─────────────────────────────────────────────────────────

class PantallaEnlazarTests(EnlaceBase):
    def setUp(self):
        super().setUp()
        self.cuenta_a = crear_cuenta(self.a, 'Xavier en Panadería', '0981112233', 'xavier.panaderia@example.com',
                                     CLAVE_TIENDA)
        self.ruta = reverse('comprador_enlazar', args=[self.a.slug])
        self.cliente_x = self.entrar_como(self.x)

    def datos(self, **extra):
        datos = {'usuario': 'xavier.panaderia@example.com', 'password': CLAVE_TIENDA, 'acepto_enlace': 'on'}
        datos.update(extra)
        return {k: v for k, v in datos.items() if v is not None}

    def test_la_ruta_vive_bajo_explorar_cuenta_negocios(self):
        self.assertEqual(self.ruta, '/explorar/cuenta/negocios/panaderia/enlazar/')
        self.assertEqual(reverse('comprador_pedidos'), '/explorar/cuenta/pedidos/')

    def test_con_el_registro_cerrado_un_comprador_existente_sigue_pudiendo_vincular(self):
        # El interruptor cierra solo el alta de cuentas nuevas; quien ya tiene cuenta sigue con sus negocios.
        activacion.cambiar_registro(self.superadmin, False, 'Se cierra para la prueba')
        self.assertEqual(self.cliente_x.get(self.ruta).status_code, 200)
        respuesta = self.cliente_x.post(self.ruta, self.datos())
        self.assertRedirects(respuesta, reverse('comprador_pedidos'), fetch_redirect_response=False)
        self.assertEqual(VinculoComprador.objects.get().comprador, self.x)
        for usuario in (None, self.dueno):  # y sin sesión de comprador no hay nada que ver
            cliente = Client()
            if usuario:
                cliente.force_login(usuario)
            self.assertRedirects(cliente.get(self.ruta), reverse('comprador_ingresar'), fetch_redirect_response=False)

    def test_sin_sesion_de_comprador_lleva_al_ingreso(self):
        for metodo in ('get', 'post'):
            respuesta = getattr(Client(), metodo)(self.ruta)
            self.assertRedirects(respuesta, reverse('comprador_ingresar'), fetch_redirect_response=False)

    def test_el_formulario_muestra_el_negocio_la_casilla_sin_marcar_y_csrf(self):
        respuesta = self.cliente_x.get(self.ruta)
        html = respuesta.content.decode()
        self.assertContains(respuesta, 'Panaderia')
        casilla = re.search(r'<input[^>]*name="acepto_enlace"[^>]*>', html)
        self.assertIsNotNone(casilla)
        self.assertNotIn('checked', casilla.group(0))
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertIn('method="post"', html)
        self.assertIn('no se comparten datos nuevos', html.lower())

    def test_un_negocio_inexistente_o_sin_tienda_abierta_es_404(self):
        crear_negocio('cerrada', suscripcion=False)
        for slug in ('no-existe', 'cerrada'):
            url = reverse('comprador_enlazar', args=[slug])
            self.assertEqual(self.cliente_x.get(url).status_code, 404)
            self.assertEqual(self.cliente_x.post(url, self.datos()).status_code, 404)

    def test_credenciales_correctas_con_casilla_enlazan_y_llevan_a_mis_pedidos(self):
        respuesta = self.cliente_x.post(self.ruta, self.datos())
        self.assertRedirects(respuesta, reverse('comprador_pedidos'), fetch_redirect_response=False)
        vinculo = VinculoComprador.objects.get()
        self.assertEqual((vinculo.comprador, vinculo.cuenta), (self.x, self.cuenta_a))
        self.assertEqual(ConsentimientoComprador.objects.filter(finalidad=ENLACE).count(), 1)

    def test_credenciales_incorrectas_dan_un_mensaje_generico_y_no_enlazan(self):
        for extra in ({'password': 'mala-clave-123'}, {'usuario': 'otro@example.com'}, {'usuario': ''}):
            respuesta = self.cliente_x.post(self.ruta, self.datos(**extra))
            self.assertEqual(respuesta.status_code, 200)
            self.assertContains(respuesta, MSG_FALLO)
            self.assertNotContains(respuesta, 'xavier.panaderia@example.com')
        self.assertFalse(VinculoComprador.objects.exists())

    def test_sin_la_casilla_no_se_enlaza(self):
        respuesta = self.cliente_x.post(self.ruta, self.datos(acepto_enlace=None))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, MSG_SIN_CASILLA)
        self.assertFalse(VinculoComprador.objects.exists())

    def test_ya_vinculado_el_get_lleva_a_mis_pedidos(self):
        self.cliente_x.post(self.ruta, self.datos())
        self.assertRedirects(self.cliente_x.get(self.ruta), reverse('comprador_pedidos'), fetch_redirect_response=False)

    def test_exige_csrf_y_tiene_limite_por_ip(self):
        sin_token = Client(enforce_csrf_checks=True)
        sesion = sin_token.session
        sesion['comprador_id'] = self.x.pk
        sesion.save()
        self.assertEqual(sin_token.post(self.ruta, self.datos()).status_code, 403)
        self.assertFalse(VinculoComprador.objects.exists())
        estados = [self.cliente_x.post(self.ruta, self.datos(password='mala-clave-123')).status_code for _ in range(11)]
        self.assertEqual(estados[:10], [200] * 10)
        self.assertEqual(estados[10], 429)
        # Con el límite agotado, ni siquiera las credenciales correctas pasan.
        self.assertEqual(self.cliente_x.post(self.ruta, self.datos()).status_code, 429)
        self.assertFalse(VinculoComprador.objects.exists())

    def test_el_limite_tambien_cuenta_por_comprador_aunque_cambie_la_ip(self):
        for i in range(20):
            respuesta = self.cliente_x.post(self.ruta, self.datos(password='mala-clave-123'),
                                            REMOTE_ADDR=f'10.0.0.{i + 1}')
            self.assertEqual(respuesta.status_code, 200, i)
        respuesta = self.cliente_x.post(self.ruta, self.datos(), REMOTE_ADDR='10.0.1.1')
        self.assertEqual(respuesta.status_code, 429)
        self.assertFalse(VinculoComprador.objects.exists())

    def test_aislamiento_x_y_campos_manipulados_no_enlazan_a_otro_comprador_ni_otro_negocio(self):
        crear_cuenta(self.b, 'Xavier en Ferretería', '', 'xavier.ferreteria@example.com', CLAVE_TIENDA)
        self.cliente_x.post(self.ruta, self.datos(comprador_id=self.y.pk, comprador=self.y.pk, empresa=self.b.pk,
                                                 slug=self.b.slug, cuenta=self.cuenta_a.pk, id=self.y.pk))
        vinculo = VinculoComprador.objects.get()
        self.assertEqual((vinculo.comprador, vinculo.empresa), (self.x, self.a))
        self.assertFalse(VinculoComprador.objects.filter(comprador=self.y).exists())
        self.assertFalse(VinculoComprador.objects.filter(empresa=self.b).exists())

    def test_x_no_puede_enlazar_la_cuenta_de_y_aunque_conozca_sus_credenciales(self):
        otra = crear_cuenta(self.a, 'Cuenta de Y', '', 'y.panaderia@example.com', CLAVE_TIENDA)
        VinculoComprador.objects.create(comprador=self.y, cuenta=otra)
        respuesta = self.cliente_x.post(self.ruta, self.datos(usuario='y.panaderia@example.com'))
        self.assertContains(respuesta, MSG_FALLO)
        self.assertEqual(VinculoComprador.objects.get().comprador, self.y)

    def test_el_get_no_cambia_nada(self):
        antes = self.conteos()
        self.cliente_x.get(self.ruta)
        self.assertEqual(self.conteos(), antes)
        self.assertEqual(self.cliente_x.put(self.ruta).status_code, 405)


# ── «Mis pedidos» global ────────────────────────────────────────────────────────────────────────────────────────

class MisPedidosGlobalTests(EnlaceBase):
    def setUp(self):
        super().setUp()
        self.ruta = reverse('comprador_pedidos')
        self.vx_a = self.vincular(self.x, self.a)
        self.vx_b = self.vincular(self.x, self.b)
        self.vy_a = self.vincular(self.y, self.a)
        self.cliente_x = self.entrar_como(self.x)
        self.cliente_y = self.entrar_como(self.y)

    def test_sin_sesion_va_al_ingreso_tambien_con_el_registro_cerrado(self):
        self.assertRedirects(Client().get(self.ruta), reverse('comprador_ingresar'), fetch_redirect_response=False)
        activacion.cambiar_registro(self.superadmin, False, 'Se cierra para la prueba')
        self.assertEqual(self.cliente_x.get(self.ruta).status_code, 200)
        self.assertRedirects(Client().get(self.ruta), reverse('comprador_ingresar'), fetch_redirect_response=False)

    def test_lista_los_pedidos_de_todos_sus_negocios_con_negocio_fecha_total_estado_y_enlace(self):
        en_a = pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11', estado='pendiente_pago')
        en_b = pedido(self.b, cuenta=self.vx_b.cuenta, total='22.22', estado='completada')
        html = self.cliente_x.get(self.ruta).content.decode()
        for venta, negocio, total, estado in ((en_a, 'Panaderia', '11.11', 'Recibido'),
                                              (en_b, 'Ferreteria', '22.22', 'Entregado')):
            self.assertIn(negocio, html)
            self.assertIn(total, html)
            self.assertIn(estado, html)
            self.assertIn(reverse('pedido_publico', args=[venta.empresa.slug, venta.token]), html)
            self.assertIn(venta.numero_factura, html)
        self.assertIn(timezone.localtime(en_a.fecha).strftime('%d/%m/%Y'), html)

    def test_es_de_solo_lectura(self):
        self.assertEqual(self.cliente_x.post(self.ruta, {'x': 1}).status_code, 405)
        self.assertEqual(self.cliente_x.delete(self.ruta).status_code, 405)
        pedido(self.a, cuenta=self.vx_a.cuenta)
        html = self.cliente_x.get(self.ruta).content.decode()
        acciones = re.findall(r'<form[^>]*action="([^"]*)"', html)
        self.assertEqual(acciones, [reverse('comprador_salir')])

    def test_aislamiento_x_y_cada_comprador_ve_solo_lo_suyo(self):
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11', nombre='Pedido de Xavier')
        pedido(self.a, cuenta=self.vy_a.cuenta, total='77.77', nombre='Pedido de Yolanda')
        html_x = self.cliente_x.get(self.ruta).content.decode()
        html_y = self.cliente_y.get(self.ruta).content.decode()
        self.assertIn('11.11', html_x)
        self.assertNotIn('77.77', html_x)
        self.assertNotIn('Yolanda', html_x)
        self.assertNotIn('y@example.com', html_x)
        self.assertIn('77.77', html_y)
        self.assertNotIn('11.11', html_y)
        self.assertNotIn('Xavier', html_y)

    def test_x_no_ve_los_pedidos_de_y_manipulando_parametros_de_la_url(self):
        pedido(self.a, cuenta=self.vy_a.cuenta, total='77.77')
        otras = [{'comprador': self.y.pk}, {'comprador_id': self.y.pk}, {'cuenta': self.vy_a.cuenta.pk},
                 {'vinculo': self.vy_a.pk}, {'empresa': self.a.pk}, {'slug': self.a.slug}, {'id': self.y.pk},
                 {'pagina': '9999'}, {'pagina': 'x'}]
        for params in otras:
            respuesta = self.cliente_x.get(self.ruta, params)
            self.assertEqual(respuesta.status_code, 200, params)
            self.assertNotIn('77.77', respuesta.content.decode(), params)

    def test_aislamiento_a_b_el_vinculo_con_a_no_da_pedidos_de_b(self):
        z = self.crear_activo('z@example.com', 'Zoe Zu')
        self.vincular(z, self.a)
        solo_a = self.entrar_como(z)
        # Pedidos de B de otra persona, de una cuenta de B con el MISMO correo de Z (hecha en caja) y de un invitado.
        cuenta_b_misma_persona = crear_cuenta(self.b, 'Zoe en B', '', 'z@example.com', CLAVE_TIENDA)
        pedido(self.b, cuenta=cuenta_b_misma_persona, total='33.33')
        pedido(self.b, cuenta=self.vx_b.cuenta, total='44.44')
        pedido(self.b, cuenta=None, total='55.55')
        pedido(self.a, cuenta=None, total='66.66')
        html = solo_a.get(self.ruta).content.decode()
        for total in ('33.33', '44.44', '55.55', '66.66'):
            self.assertNotIn(total, html)
        self.assertNotIn('Ferreteria', html)

    def test_un_vinculo_revocado_no_muestra_pedidos(self):
        pedido(self.a, cuenta=self.vx_a.cuenta, total='11.11')
        pedido(self.b, cuenta=self.vx_b.cuenta, total='22.22')
        VinculoComprador.objects.filter(pk=self.vx_a.pk).update(revocado_en=timezone.now())
        html = self.cliente_x.get(self.ruta).content.decode()
        self.assertNotIn('11.11', html)
        self.assertIn('22.22', html)  # el de B sigue vigente
        # Reactivarlo los vuelve a mostrar.
        VinculoComprador.objects.filter(pk=self.vx_a.pk).update(revocado_en=None)
        self.assertIn('11.11', self.cliente_x.get(self.ruta).content.decode())

    def test_un_pedido_cuya_empresa_no_es_la_del_vinculo_no_se_muestra(self):
        # Defensa en profundidad: aunque un pedido de B apuntara a una cuenta de A, no se lista.
        raro = pedido(self.b, cuenta=self.vx_a.cuenta, total='88.88')
        self.assertNotIn('88.88', self.cliente_x.get(self.ruta).content.decode())
        self.assertEqual(raro.empresa, self.b)

    def test_sin_pedidos_dice_que_no_hay(self):
        self.assertContains(self.cliente_y.get(self.ruta), 'Todavía no tienes pedidos')

    def test_el_pedido_cancelado_se_muestra_como_cancelado(self):
        pedido(self.a, cuenta=self.vx_a.cuenta, estado='anulada')
        self.assertContains(self.cliente_x.get(self.ruta), 'Cancelado')

    def test_pagina_de_a_20_y_numero_fijo_de_consultas(self):
        for i in range(25):
            pedido(self.a if i % 2 else self.b, cuenta=self.vx_a.cuenta if i % 2 else self.vx_b.cuenta,
                   total=f'{i + 100}.00')
        with CaptureQueriesContext(connection) as pocas:
            primera = self.cliente_x.get(self.ruta)
        self.assertEqual(len(re.findall(r'data-pedido="', primera.content.decode())), 20)
        segunda = self.cliente_x.get(self.ruta, {'pagina': 2})
        self.assertEqual(len(re.findall(r'data-pedido="', segunda.content.decode())), 5)
        pedido(self.a, cuenta=self.vx_a.cuenta)
        with CaptureQueriesContext(connection) as muchas:
            self.cliente_x.get(self.ruta)
        self.assertEqual(len(muchas), len(pocas))

    def test_la_pagina_de_la_cuenta_lista_solo_mis_negocios_vinculados(self):
        z = self.crear_activo('z@example.com', 'Zoe Zu')
        html_x = self.cliente_x.get(reverse('comprador_cuenta')).content.decode()
        html_z = self.entrar_como(z).get(reverse('comprador_cuenta')).content.decode()
        self.assertIn('Panaderia', html_x)
        self.assertIn('Ferreteria', html_x)
        self.assertIn(self.ruta, html_x)
        self.assertNotIn('Panaderia', html_z)
        self.assertNotIn('Ferreteria', html_z)
        html_y = self.cliente_y.get(reverse('comprador_cuenta')).content.decode()
        self.assertIn('Panaderia', html_y)
        self.assertNotIn('Ferreteria', html_y)

    def test_pedidos_del_comprador_es_el_unico_camino_de_la_lista(self):
        venta = pedido(self.a, cuenta=self.vx_a.cuenta)
        pedido(self.a, cuenta=self.vy_a.cuenta)
        self.assertEqual([v.pk for v in enlace.pedidos_del_comprador(self.x)], [venta.pk])


# ── Casilla y gancho para el checkout ───────────────────────────────────────────────────────────────────────────

class CasillaYGanchoTests(EnlaceBase):
    def test_la_casilla_no_viene_marcada_y_trae_el_aviso_literal(self):
        html = enlace.casilla_html(self.request_de(self.x), self.a)
        casilla = re.search(r'<input[^>]*name="compartir_con_negocio"[^>]*>', html)
        self.assertIsNotNone(casilla)
        self.assertIn('type="checkbox"', casilla.group(0))
        self.assertNotIn('checked', casilla.group(0))
        self.assertIn(AVISO.format('Panaderia'), html)
        self.assertEqual(enlace.CAMPO_CASILLA, 'compartir_con_negocio')

    def test_el_nombre_del_negocio_va_escapado(self):
        self.a.nombre = '<b>Pan</b> & Co'
        self.a.save(update_fields=['nombre'])
        html = enlace.casilla_html(self.request_de(self.x), self.a)
        self.assertNotIn('<b>Pan</b>', html)
        self.assertIn('&lt;b&gt;Pan&lt;/b&gt; &amp; Co', html)

    def test_no_se_muestra_si_no_corresponde(self):
        self.assertEqual(enlace.casilla_html(self.request_de(None), self.a), '')          # sin comprador
        self.vincular(self.x, self.a)
        self.assertEqual(enlace.casilla_html(self.request_de(self.x), self.a), '')        # ya vinculado
        self.assertNotEqual(enlace.casilla_html(self.request_de(self.x), self.b), '')     # pero en B sí
        cerrada, _ = crear_negocio('cerrada', suscripcion=False)
        self.assertEqual(enlace.casilla_html(self.request_de(self.y), cerrada), '')       # tienda no disponible
        # Con el registro cerrado (solo cierra el alta de cuentas nuevas) el comprador existente la sigue viendo.
        activacion.cambiar_registro(self.superadmin, False, 'Se cierra para la prueba')
        self.assertNotEqual(enlace.casilla_html(self.request_de(self.y), self.a), '')

    def test_se_muestra_otra_vez_si_el_vinculo_esta_revocado(self):
        vinculo = self.vincular(self.x, self.a)
        VinculoComprador.objects.filter(pk=vinculo.pk).update(revocado_en=timezone.now())
        self.assertNotEqual(enlace.casilla_html(self.request_de(self.x), self.a), '')

    def test_el_template_tag_dibuja_lo_mismo_que_la_funcion(self):
        request = self.request_de(self.x)
        plantilla = Template('{% load megasistema_enlace %}{% casilla_enlace_negocio empresa %}')
        html = plantilla.render(Context({'request': request, 'empresa': self.a}))
        self.assertEqual(html, enlace.casilla_html(request, self.a))
        self.assertIn('name="compartir_con_negocio"', html)
        self.assertEqual(Template('{% load megasistema_enlace %}{% casilla_enlace_negocio empresa %}').render(
            Context({'request': self.request_de(None), 'empresa': self.a})), '')

    def test_el_gancho_enlaza_con_la_casilla_y_liga_el_pedido(self):
        venta = pedido(self.a)
        resultado = enlace.enlazar_desde_pedido(self.request_de(self.x, {'compartir_con_negocio': 'on'}), venta)
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        self.assertEqual(venta.cuenta_cliente_id, resultado.cuenta.pk)  # también en la instancia que sigue en la vista
        venta.refresh_from_db()
        self.assertEqual(venta.cuenta_cliente_id, resultado.cuenta.pk)

    def test_el_gancho_sin_casilla_no_crea_nada(self):
        venta = pedido(self.a)
        antes = self.conteos()
        for post in ({}, {'compartir_con_negocio': ''}, {'compartir_con_negocio': 'false'},
                     {'compartir_con_negocio': '0'}):
            resultado = enlace.enlazar_desde_pedido(self.request_de(self.x, post), venta)
            self.assertEqual(resultado.estado, enlace.SIN_CONSENTIMIENTO, post)
        self.assertEqual(self.conteos(), antes)
        venta.refresh_from_db()
        self.assertIsNone(venta.cuenta_cliente_id)

    def test_el_gancho_usa_el_negocio_del_pedido_y_no_uno_enviado_por_el_navegador(self):
        venta = pedido(self.a)
        enlace.enlazar_desde_pedido(self.request_de(self.x, {
            'compartir_con_negocio': 'on', 'empresa': self.b.pk, 'slug': self.b.slug, 'comprador_id': self.y.pk}),
            venta)
        self.assertEqual(list(VinculoComprador.objects.values_list('comprador_id', 'empresa_id')),
                         [(self.x.pk, self.a.pk)])

    def test_el_gancho_sin_sesion_de_comprador_no_hace_nada(self):
        venta = pedido(self.a)
        antes = self.conteos()
        self.assertEqual(enlace.enlazar_desde_pedido(
            self.request_de(None, {'compartir_con_negocio': 'on'}), venta).estado, enlace.SIN_COMPRADOR)
        self.assertEqual(self.conteos(), antes)

    def test_el_gancho_con_el_registro_cerrado_sigue_enlazando_a_un_comprador_existente(self):
        activacion.cambiar_registro(self.superadmin, False, 'Se cierra para la prueba')
        venta = pedido(self.a)
        resultado = enlace.enlazar_desde_pedido(self.request_de(self.x, {'compartir_con_negocio': 'on'}), venta)
        self.assertEqual(resultado.estado, enlace.ENLAZADO)
        self.assertEqual(venta.cuenta_cliente_id, resultado.cuenta.pk)

    def test_el_gancho_con_cuenta_ya_vinculada_liga_el_pedido_sin_pedir_la_casilla(self):
        vinculo = self.vincular(self.x, self.a)
        venta = pedido(self.a)
        resultado = enlace.enlazar_desde_pedido(self.request_de(self.x), venta)
        self.assertEqual(resultado.estado, enlace.YA_VINCULADO)
        self.assertEqual(venta.cuenta_cliente_id, vinculo.cuenta_id)

    def test_el_gancho_con_cuenta_existente_pide_credenciales_y_no_rompe_el_pedido(self):
        crear_cuenta(self.a, 'Otra', '', 'x@example.com', CLAVE_TIENDA)
        venta = pedido(self.a)
        resultado = enlace.enlazar_desde_pedido(self.request_de(self.x, {'compartir_con_negocio': 'on'}), venta)
        self.assertEqual(resultado.estado, enlace.REQUIERE_CREDENCIALES)
        self.assertEqual(resultado.url_credenciales, reverse('comprador_enlazar', args=[self.a.slug]))
        self.assertIsNone(venta.cuenta_cliente_id)

    def test_el_gancho_nunca_lanza_aunque_el_enlace_falle(self):
        venta = pedido(self.a)
        antes = self.conteos()
        with mock.patch('megasistema.enlace.enlazar_en_pedido', side_effect=RuntimeError('boom')):
            resultado = enlace.enlazar_desde_pedido(self.request_de(self.x, {'compartir_con_negocio': 'on'}), venta)
        self.assertEqual(resultado.estado, enlace.ERROR)
        self.assertEqual(self.conteos(), antes)

    def test_cuenta_vinculada_devuelve_solo_la_cuenta_del_comprador_en_ese_negocio(self):
        vinculo = self.vincular(self.x, self.a)
        self.vincular(self.y, self.a)
        self.assertEqual(enlace.cuenta_vinculada(self.request_de(self.x), self.a), vinculo.cuenta)
        self.assertIsNone(enlace.cuenta_vinculada(self.request_de(self.x), self.b))
        self.assertIsNone(enlace.cuenta_vinculada(self.request_de(None), self.a))
        VinculoComprador.objects.filter(pk=vinculo.pk).update(revocado_en=timezone.now())
        self.assertIsNone(enlace.cuenta_vinculada(self.request_de(self.x), self.a))
        CuentaCliente.objects.filter(pk=vinculo.cuenta_id).update(activa=False)
        VinculoComprador.objects.filter(pk=vinculo.pk).update(revocado_en=None)
        self.assertIsNone(enlace.cuenta_vinculada(self.request_de(self.x), self.a))
