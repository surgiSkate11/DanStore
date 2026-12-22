"""Mega sistema F4 (S10 de odd/tasks/mega-m1.md): monitoreo y alertas del superadmin.

Solo conteos y tiempos, nunca datos personales (D4). Todo se prueba por el cliente de pruebas (lo que recibe cada
rol), salvo el contador de visitas, que además se mira en la base (una escritura por sesión, día y negocio).
"""
import re
from datetime import timedelta
from itertools import count
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from clientes.models import Cliente
from empresas.models import AjustesTienda, Empresa
from productos.models import Producto
from usuarios.models import UserProfile
from ventas.auditoria import auditar
from ventas.models import ComprobantePago, RegistroAuditoria, ReclamoPedido, Venta

from . import activacion
from .models import VisitaDia
from .tests import CLAVE, MD5, crear_negocio
from .tests_directorio import abrir_directorio, dar_resena

_serie = count(1)
SECRETOS = ['Zoila Quispe', '0998887766', 'zoila@example.com', '0102030405', 'reclamo-muy-privado',
            'comentario-privado', '10.9.8.7']


def pedido(empresa, estado='pendiente_pago', hace=timedelta(0), canal='tienda'):
    """Pedido (o venta de mostrador) con datos personales a propósito: ninguna pantalla debe mostrarlos."""
    n = next(_serie)
    cliente = Cliente.objects.create(nombre='Zoila Quispe', ruc_cedula=f'P{n}', email='zoila@example.com',
                                     telefono='0998887766')
    venta = Venta.objects.create(empresa=empresa, cliente=cliente, estado=estado, canal=canal,
                                 nombre_cliente='Zoila Quispe', telefono_contacto='0998887766',
                                 ruc_cliente='0102030405')
    if hace:
        Venta.objects.filter(pk=venta.pk).update(creado_en=timezone.now() - hace)
    return venta


def comprobante(venta, estado='rechazado', hace=timedelta(0)):
    c = ComprobantePago.objects.create(venta=venta, imagen='comprobantes/x.png', monto_declarado=1, estado=estado,
                                       revisado_en=timezone.now() - hace)
    return c


def confirmacion(venta, minutos, accion='pedido_confirmar_pago', hace=timedelta(days=1)):
    """Deja en la auditoría real las dos marcas (pedido creado y confirmado) separadas por `minutos`."""
    inicio = timezone.now() - hace
    creado = auditar(venta.empresa, None, 'pedido_creado', venta, 'Pedido recibido')
    confirmado = auditar(venta.empresa, None, accion, venta, 'Pedido confirmado')
    RegistroAuditoria.objects.filter(pk=creado.pk).update(creado=inicio)
    RegistroAuditoria.objects.filter(pk=confirmado.pk).update(creado=inicio + timedelta(minutes=minutos))


def reclamo(venta, hace=timedelta(0), atendido=False):
    r = ReclamoPedido.objects.create(venta=venta, texto='reclamo-muy-privado', atendido=atendido)
    if hace:
        ReclamoPedido.objects.filter(pk=r.pk).update(creado_en=timezone.now() - hace)
    return r


def valor(html, nombre):
    """Texto del indicador `data-indicador="nombre"` dentro de `html` (None si no está)."""
    m = re.search(rf'data-indicador="{nombre}"[^>]*>\s*([^<]*?)\s*<', html)
    return m.group(1) if m else None


def total(html, nombre):
    m = re.search(rf'data-total="{nombre}"[^>]*>\s*([^<]*?)\s*<', html)
    return m.group(1) if m else None


def fila(html, slug):
    m = re.search(rf'<tr data-negocio="{slug}">(.*?)</tr>', html, re.S)
    return m.group(1) if m else ''


def alertas_en(html):
    return set(re.findall(r'data-alerta="([a-z_]+)" data-negocio="([^"]*)"', html))


@override_settings(PASSWORD_HASHERS=MD5)
class BaseMonitoreo(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superadmin = User.objects.create_superuser('super', 's@example.com', CLAVE)
        cls.alfa, cls.dueno_alfa = cls.activo('alfa')
        cls.beta, cls.dueno_beta = cls.activo('beta')
        cls.empleado = User.objects.create_user('empleado_alfa', password=CLAVE)
        UserProfile.objects.update_or_create(user=cls.empleado, defaults={'empresa': cls.alfa, 'rol': 'employee'})

    @classmethod
    def activo(cls, slug, **kw):
        empresa, dueno = crear_negocio(slug, **kw)
        assert activacion.cambiar(empresa, cls.superadmin, True, 'Piloto').ok
        return empresa, dueno

    def ver(self, nombre, *args, usuario='super', **params):
        cliente = Client()
        if usuario == 'super':
            cliente.force_login(self.superadmin)
        elif usuario:
            cliente.force_login(usuario)
        return cliente.get(reverse(nombre, args=args), params)

    def html(self, nombre, *args, **params):
        respuesta = self.ver(nombre, *args, **params)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()

    def sin_secretos(self, html):
        for secreto in SECRETOS:
            self.assertNotIn(secreto, html)


class AccesoTests(BaseMonitoreo):
    def test_las_rutas_estan_bajo_saas_mega(self):
        self.assertEqual(reverse('mega_monitoreo'), '/saas/mega/monitoreo/')
        self.assertEqual(reverse('mega_alertas'), '/saas/mega/alertas/')

    def test_solo_el_superadmin_entra(self):
        for nombre in ('mega_monitoreo', 'mega_alertas'):
            self.assertEqual(self.ver(nombre).status_code, 200, nombre)
            self.assertEqual(self.ver(nombre, usuario=None).status_code, 302, nombre)
            self.assertIn('/login', self.ver(nombre, usuario=None)['Location'])
            for usuario in (self.dueno_alfa, self.empleado):
                self.assertEqual(self.ver(nombre, usuario=usuario).status_code, 403, nombre)

    def test_la_ficha_con_indicadores_sigue_siendo_solo_del_superadmin(self):
        self.assertEqual(self.ver('mega_ficha', self.alfa.pk).status_code, 200)
        for usuario in (None, self.dueno_alfa, self.empleado):
            self.assertIn(self.ver('mega_ficha', self.alfa.pk, usuario=usuario).status_code, (302, 403))

    def test_solo_se_lee_por_get(self):
        c = Client()
        c.force_login(self.superadmin)
        for nombre in ('mega_monitoreo', 'mega_alertas'):
            self.assertEqual(c.post(reverse(nombre)).status_code, 405, nombre)


class VisitaDiaModeloTests(BaseMonitoreo):
    def test_solo_guarda_negocio_fecha_origen_y_total(self):
        campos = {f.name for f in VisitaDia._meta.get_fields()}
        self.assertEqual(campos, {'id', 'empresa', 'fecha', 'origen', 'total'})

    def test_es_unica_por_negocio_fecha_y_origen(self):
        hoy = timezone.localdate()
        VisitaDia.objects.create(empresa=self.alfa, fecha=hoy, origen='explorar', total=1)
        VisitaDia.objects.create(empresa=self.alfa, fecha=hoy, origen='directo', total=1)
        VisitaDia.objects.create(empresa=self.beta, fecha=hoy, origen='explorar', total=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            VisitaDia.objects.create(empresa=self.alfa, fecha=hoy, origen='explorar', total=1)


class VisitasTests(BaseMonitoreo):
    def setUp(self):
        abrir_directorio(True)

    def visitante(self):
        """Cliente con sesión de Django ya existente (como quien ya navegó por la tienda)."""
        cliente = Client(REMOTE_ADDR='10.9.8.7')
        sesion = cliente.session
        sesion['otra_cosa'] = 1
        sesion.save()
        return cliente

    def abrir(self, cliente, slug='alfa'):
        respuesta = cliente.get(reverse('explorar_negocio', args=[slug]))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def total_de(self, empresa):
        return sum(VisitaDia.objects.filter(empresa=empresa).values_list('total', flat=True))

    def escrituras(self, contexto):
        return [q['sql'] for q in contexto.captured_queries
                if q['sql'].split(' ')[0] in ('INSERT', 'UPDATE') and 'megasistema_visitadia' in q['sql']]

    def test_una_visita_suma_uno_con_origen_explorar_y_la_fecha_de_hoy(self):
        self.abrir(self.visitante())
        fila_ = VisitaDia.objects.get(empresa=self.alfa)
        self.assertEqual((fila_.fecha, fila_.origen, fila_.total), (timezone.localdate(), 'explorar', 1))

    def test_la_misma_sesion_escribe_una_sola_vez_por_dia_y_negocio(self):
        cliente = self.visitante()
        self.abrir(cliente)
        with CaptureQueriesContext(connection) as contexto:
            for _ in range(3):
                self.abrir(cliente)
        self.assertEqual(self.escrituras(contexto), [])
        self.assertEqual(self.total_de(self.alfa), 1)
        self.assertEqual(VisitaDia.objects.count(), 1)

    def test_sesiones_distintas_suman_en_la_misma_fila(self):
        self.abrir(self.visitante())
        self.abrir(self.visitante())
        self.assertEqual(VisitaDia.objects.filter(empresa=self.alfa).count(), 1)
        self.assertEqual(self.total_de(self.alfa), 2)

    def test_otro_negocio_en_la_misma_sesion_cuenta_aparte(self):
        cliente = self.visitante()
        self.abrir(cliente, 'alfa')
        self.abrir(cliente, 'beta')
        self.assertEqual((self.total_de(self.alfa), self.total_de(self.beta)), (1, 1))

    def test_otro_dia_vuelve_a_contar_y_la_marca_de_sesion_no_crece(self):
        cliente = self.visitante()
        self.abrir(cliente)
        ayer = timezone.localdate() - timedelta(days=1)
        with mock.patch('megasistema.visitas.hoy', return_value=ayer):
            self.abrir(cliente, 'beta')
        self.abrir(cliente)  # hoy otra vez: la marca de ayer ya no vale
        self.assertEqual(self.total_de(self.alfa), 2)
        self.assertEqual(VisitaDia.objects.get(empresa=self.beta).fecha, ayer)
        marca = cliente.session['mega_visitas']
        self.assertEqual(len(marca['e']), 1)  # solo lo de hoy

    def test_la_marca_de_sesion_esta_acotada(self):
        cliente = self.visitante()
        extra = [self.activo(f'neg{i}')[0] for i in range(3)]
        with mock.patch('megasistema.visitas.MAX_NEGOCIOS_POR_SESION', 2):
            self.abrir(cliente, 'alfa')
            self.abrir(cliente, 'beta')
            self.abrir(cliente, extra[0].slug)
        self.assertEqual(len(cliente.session['mega_visitas']['e']), 2)
        self.assertEqual(self.total_de(extra[0]), 0)  # sobre el tope no se cuenta, no se guarda más

    def test_el_superadmin_no_cuenta(self):
        cliente = Client()
        cliente.force_login(self.superadmin)
        self.abrir(cliente)
        self.assertEqual(VisitaDia.objects.count(), 0)
        abrir_directorio(False)  # vista previa con el directorio cerrado: tampoco
        self.abrir(cliente)
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_sin_sesion_no_cuenta_ni_crea_una_solo_para_contar(self):
        respuesta = self.abrir(Client())
        self.assertEqual(VisitaDia.objects.count(), 0)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, respuesta.cookies)
        self.assertEqual(Session.objects.count(), 0)

    def test_no_cuentan_las_paginas_que_no_existen_ni_la_lista(self):
        cliente = self.visitante()
        self.assertEqual(cliente.get(reverse('explorar_negocio', args=['no-existe'])).status_code, 404)
        self.assertEqual(cliente.get(reverse('explorar_inicio')).status_code, 200)
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_un_negocio_no_visible_no_cuenta(self):
        dormido, _ = crear_negocio('dormido')  # sin activar en el mega: 404
        cliente = self.visitante()
        self.assertEqual(cliente.get(reverse('explorar_negocio', args=[dormido.slug])).status_code, 404)
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_head_no_cuenta(self):
        cliente = self.visitante()
        cliente.head(reverse('explorar_negocio', args=['alfa']))
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_no_guarda_ip_ni_datos_de_la_persona(self):
        cliente = self.visitante()
        self.abrir(cliente)
        guardado = ' '.join(str(v) for v in VisitaDia.objects.values_list('empresa_id', 'fecha', 'origen', 'total'))
        self.assertNotIn('10.9.8.7', guardado)
        marca = str(cliente.session['mega_visitas'])
        self.assertNotIn('10.9.8.7', marca)
        self.assertEqual(set(cliente.session['mega_visitas']), {'f', 'e'})
        self.assertEqual(cliente.session['mega_visitas']['e'], [f'explorar:{self.alfa.pk}'])


class ConteosTests(BaseMonitoreo):
    def setUp(self):
        hoy = timezone.localdate()
        VisitaDia.objects.create(empresa=self.alfa, fecha=hoy, origen='explorar', total=4)
        VisitaDia.objects.create(empresa=self.alfa, fecha=hoy - timedelta(days=2), origen='directo', total=1)
        VisitaDia.objects.create(empresa=self.alfa, fecha=hoy - timedelta(days=40), origen='explorar', total=9)
        VisitaDia.objects.create(empresa=self.beta, fecha=hoy, origen='explorar', total=2)
        # alfa: 4 pedidos de la tienda (1 cancelado) + uno viejo + una venta de mostrador; beta: 2 y 1 cancelado
        pedido(self.alfa)
        pedido(self.alfa, 'completada')
        pedido(self.alfa, 'anulada')
        pedido(self.alfa, 'pagado')
        pedido(self.alfa, 'anulada', hace=timedelta(days=40))
        pedido(self.alfa, 'completada', canal='mostrador')
        pedido(self.beta, 'pendiente_pago')
        pedido(self.beta, 'anulada')
        pedido(self.beta, 'anulada')
        # comprobantes rechazados: alfa 2 (uno viejo no cuenta, uno aprobado no cuenta), beta 1
        comprobante(pedido(self.alfa, 'pendiente_pago'))
        comprobante(pedido(self.alfa, 'pendiente_pago'), 'rechazado', hace=timedelta(days=45))
        comprobante(pedido(self.alfa, 'pagado'), 'aprobado')
        comprobante(pedido(self.beta, 'pendiente_pago'))
        # reseñas: alfa 5 y 5 visibles + una oculta de 1; beta 2
        dar_resena(self.alfa, 5)
        dar_resena(self.alfa, 5)
        dar_resena(self.alfa, 1, visible=False)
        dar_resena(self.beta, 2)
        # reclamos: alfa 1 abierto y 1 atendido; beta 2 abiertos
        reclamo(pedido(self.alfa, 'completada'))
        reclamo(pedido(self.alfa, 'completada'), atendido=True)
        reclamo(pedido(self.beta, 'completada'))
        reclamo(pedido(self.beta, 'anulada'))

    def test_ficha_de_alfa_cuenta_solo_lo_de_alfa(self):
        html = self.html('mega_ficha', self.alfa.pk)
        self.assertEqual(valor(html, 'visitas'), '5')              # 4 + 1; la de hace 40 días queda fuera
        # 4 sueltos + 3 de los comprobantes + 2 de los reclamos + 3 de las reseñas; el de hace 40 días y el de mostrador no
        self.assertEqual(valor(html, 'pedidos'), '12')
        self.assertEqual(valor(html, 'cancelados'), '1')
        self.assertEqual(valor(html, 'rechazados'), '1')
        self.assertEqual(valor(html, 'reclamos_abiertos'), '1')

    def test_resenas_solo_las_visibles_con_su_promedio(self):
        html = self.html('mega_ficha', self.alfa.pk)
        self.assertEqual(valor(html, 'resenas'), '2')
        self.assertRegex(valor(html, 'promedio_resenas'), r'^5[.,]0$')
        html_beta = self.html('mega_ficha', self.beta.pk)
        self.assertEqual(valor(html_beta, 'resenas'), '1')
        self.assertRegex(valor(html_beta, 'promedio_resenas'), r'^2[.,]0$')

    def test_ficha_de_beta_no_mezcla_con_alfa(self):
        html = self.html('mega_ficha', self.beta.pk)
        self.assertEqual(valor(html, 'visitas'), '2')
        self.assertEqual(valor(html, 'pedidos'), '7')   # 3 sueltos + 1 del comprobante + 1 de la reseña + 2 de reclamos
        self.assertEqual(valor(html, 'cancelados'), '3')  # 2 sueltos + el del reclamo
        self.assertEqual(valor(html, 'rechazados'), '1')
        self.assertEqual(valor(html, 'reclamos_abiertos'), '2')

    def test_sin_resenas_dice_sin_datos_en_el_promedio(self):
        gamma, _ = self.activo('gamma')
        html = self.html('mega_ficha', gamma.pk)
        self.assertEqual(valor(html, 'resenas'), '0')
        self.assertEqual(valor(html, 'promedio_resenas'), 'sin datos')
        self.assertEqual(valor(html, 'visitas'), '0')
        self.assertEqual(valor(html, 'pedidos'), '0')

    def test_el_total_suma_los_negocios(self):
        html = self.html('mega_monitoreo')
        self.assertEqual(total(html, 'visitas'), '7')
        self.assertEqual(total(html, 'pedidos'), '19')
        self.assertEqual(total(html, 'cancelados'), '4')
        self.assertEqual(total(html, 'rechazados'), '2')
        self.assertEqual(total(html, 'reclamos_abiertos'), '3')
        self.assertEqual(total(html, 'resenas'), '3')
        # promedio ponderado por reseña (5+5+2)/3 = 4,0; no el promedio de los dos promedios (3,5)
        self.assertRegex(total(html, 'promedio_resenas'), r'^4[.,]0$')

    def test_la_tabla_trae_una_fila_por_negocio_con_sus_numeros(self):
        html = self.html('mega_monitoreo')
        alfa, beta = fila(html, 'alfa'), fila(html, 'beta')
        self.assertEqual(valor(alfa, 'visitas'), '5')
        self.assertEqual(valor(alfa, 'pedidos'), '12')
        self.assertEqual(valor(alfa, 'reclamos_abiertos'), '1')
        self.assertEqual(valor(beta, 'visitas'), '2')
        self.assertEqual(valor(beta, 'cancelados'), '3')
        self.assertEqual(valor(beta, 'reclamos_abiertos'), '2')

    def test_ventana_por_defecto_30_dias_y_configurable(self):
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk), 'visitas'), '5')
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias='1'), 'visitas'), '4')   # solo hoy
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias='2'), 'visitas'), '4')
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias='3'), 'visitas'), '5')
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias='60'), 'visitas'), '14')
        self.assertEqual(total(self.html('mega_monitoreo', dias='1'), 'visitas'), '6')
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias='60'), 'cancelados'), '2')

    def test_ventana_invalida_vuelve_a_30(self):
        for malo in ('abc', '0', '-3', '99999', '²', '1.5', ''):
            self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias=malo), 'visitas'), '5', malo)

    def test_ventana_con_miles_de_digitos_no_da_500(self):
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias='9' * 5000), 'visitas'), '5')

    def test_monitoreo_avisa_que_sin_sesion_no_se_cuenta(self):
        self.assertIn('sin sesión', self.html('mega_monitoreo'))

    def test_los_comprobantes_y_pedidos_de_otro_negocio_no_se_mezclan(self):
        solo_beta = self.html('mega_ficha', self.beta.pk)
        self.assertEqual(valor(solo_beta, 'rechazados'), '1')

    def test_la_venta_de_mostrador_no_es_pedido_online(self):
        gamma, _ = self.activo('gamma')
        pedido(gamma, 'completada', canal='mostrador')
        self.assertEqual(valor(self.html('mega_ficha', gamma.pk), 'pedidos'), '0')


class TiempoDeConfirmacionTests(BaseMonitoreo):
    def test_promedio_derivado_de_la_auditoria_sin_campo_nuevo(self):
        confirmacion(pedido(self.alfa), 10)
        confirmacion(pedido(self.alfa), 30, accion='pedido_aceptar_efectivo')
        html = self.html('mega_ficha', self.alfa.pk)
        self.assertEqual(valor(html, 'tiempo_confirmacion'), '20 min')
        self.assertIn('Tiempo de confirmación', html)

    def test_sin_confirmaciones_dice_sin_datos(self):
        auditar(self.alfa, None, 'pedido_creado', pedido(self.alfa), 'Pedido recibido')
        html = self.html('mega_ficha', self.alfa.pk)
        self.assertEqual(valor(html, 'tiempo_confirmacion'), 'sin datos')

    def test_negocio_sin_pedidos_dice_sin_datos(self):
        self.assertEqual(valor(self.html('mega_ficha', self.beta.pk), 'tiempo_confirmacion'), 'sin datos')

    def test_otras_acciones_no_son_confirmacion(self):
        confirmacion(pedido(self.alfa), 50, accion='pedido_cancelar')
        confirmacion(pedido(self.alfa), 50, accion='pedido_rechazar_pago')
        confirmacion(pedido(self.alfa), 50, accion='pedido_avanzar')
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk), 'tiempo_confirmacion'), 'sin datos')

    def test_no_se_mezcla_con_otro_negocio_y_el_total_pesa_por_pedido(self):
        confirmacion(pedido(self.alfa), 10)
        confirmacion(pedido(self.alfa), 10)
        confirmacion(pedido(self.alfa), 10)
        confirmacion(pedido(self.beta), 70)
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk), 'tiempo_confirmacion'), '10 min')
        self.assertEqual(valor(self.html('mega_ficha', self.beta.pk), 'tiempo_confirmacion'), '1 h 10 min')
        html = self.html('mega_monitoreo')
        self.assertEqual(valor(fila(html, 'alfa'), 'tiempo_confirmacion'), '10 min')
        self.assertEqual(valor(fila(html, 'beta'), 'tiempo_confirmacion'), '1 h 10 min')
        self.assertEqual(total(html, 'tiempo_confirmacion'), '25 min')  # (10+10+10+70)/4

    def test_menos_de_un_minuto(self):
        confirmacion(pedido(self.alfa), 0)
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk), 'tiempo_confirmacion'), 'menos de 1 min')

    def test_respeta_la_ventana(self):
        confirmacion(pedido(self.alfa), 10, hace=timedelta(days=40))
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk), 'tiempo_confirmacion'), 'sin datos')
        self.assertEqual(valor(self.html('mega_ficha', self.alfa.pk, dias='60'), 'tiempo_confirmacion'), '10 min')


class AlertasTests(BaseMonitoreo):
    def test_sin_horario_aparece_y_desaparece_al_corregir(self):
        sin, _ = crear_negocio('sinhorario', horario=False)
        self.assertIn(('sin_horario', 'sinhorario'), alertas_en(self.html('mega_alertas')))
        self.assertIn(('sin_horario', 'sinhorario'), alertas_en(self.html('mega_ficha', sin.pk)))
        AjustesTienda.de(sin).confirmar_horario()
        self.assertNotIn(('sin_horario', 'sinhorario'), alertas_en(self.html('mega_alertas')))
        self.assertNotIn(('sin_horario', 'sinhorario'), alertas_en(self.html('mega_ficha', sin.pk)))

    def test_sin_productos_aparece_y_desaparece_al_corregir(self):
        sin, _ = crear_negocio('sinstock', producto=False)
        self.assertIn(('sin_productos', 'sinstock'), alertas_en(self.html('mega_alertas')))
        from .tests import crear_producto
        producto = crear_producto(sin, stock=0)  # existe pero sin existencias: sigue la alerta
        self.assertIn(('sin_productos', 'sinstock'), alertas_en(self.html('mega_alertas')))
        Producto.objects.filter(pk=producto.pk).update(stock=3)
        self.assertNotIn(('sin_productos', 'sinstock'), alertas_en(self.html('mega_alertas')))
        Producto.objects.filter(pk=producto.pk).update(estado='vendido')  # deja de ser vendible: vuelve
        self.assertIn(('sin_productos', 'sinstock'), alertas_en(self.html('mega_alertas')))

    def test_reclamos_sin_atender_pasadas_48_horas(self):
        venta = pedido(self.alfa, 'completada')
        r = reclamo(venta, hace=timedelta(hours=47))
        self.assertNotIn('reclamos_sin_atender', {c for c, _ in alertas_en(self.html('mega_alertas'))})
        ReclamoPedido.objects.filter(pk=r.pk).update(creado_en=timezone.now() - timedelta(hours=49))
        self.assertIn(('reclamos_sin_atender', 'alfa'), alertas_en(self.html('mega_alertas')))
        self.assertIn(('reclamos_sin_atender', 'alfa'), alertas_en(self.html('mega_ficha', self.alfa.pk)))
        ReclamoPedido.objects.filter(pk=r.pk).update(atendido=True)  # el dueño lo atiende: desaparece
        self.assertNotIn(('reclamos_sin_atender', 'alfa'), alertas_en(self.html('mega_alertas')))
        self.assertNotIn(('reclamos_sin_atender', 'alfa'), alertas_en(self.html('mega_ficha', self.alfa.pk)))

    def test_negocio_completo_no_tiene_alertas(self):
        self.assertEqual(alertas_en(self.html('mega_alertas')), set())
        self.assertIn('No hay alertas abiertas', self.html('mega_alertas'))

    def test_la_ficha_solo_muestra_las_alertas_de_su_negocio(self):
        sin, _ = crear_negocio('sinhorario', horario=False)
        self.assertEqual(alertas_en(self.html('mega_ficha', self.alfa.pk)), set())
        self.assertEqual(alertas_en(self.html('mega_ficha', sin.pk)), {('sin_horario', 'sinhorario')})

    def test_reclamo_de_otro_negocio_no_alerta_a_este(self):
        reclamo(pedido(self.beta, 'completada'), hace=timedelta(days=5))
        self.assertEqual(alertas_en(self.html('mega_ficha', self.alfa.pk)), set())
        self.assertEqual(alertas_en(self.html('mega_ficha', self.beta.pk)), {('reclamos_sin_atender', 'beta')})

    def test_una_empresa_suspendida_no_genera_alertas_en_la_lista_general(self):
        sin, _ = crear_negocio('suspendida', horario=False)
        Empresa.objects.filter(pk=sin.pk).update(activa=False)
        self.assertNotIn(('sin_horario', 'suspendida'), alertas_en(self.html('mega_alertas')))

    def test_la_lista_dice_cuantas_alertas_hay(self):
        crear_negocio('sinhorario', horario=False)
        crear_negocio('sinstock', producto=False)
        html = self.html('mega_alertas')
        self.assertEqual(total(html, 'alertas'), '2')


class PrivacidadTests(BaseMonitoreo):
    def setUp(self):
        venta = pedido(self.alfa, 'completada', hace=timedelta(days=3))
        reclamo(venta, hace=timedelta(days=5))
        dar_resena(self.alfa, 4)
        comprobante(pedido(self.alfa))
        confirmacion(pedido(self.alfa), 5)
        crear_negocio('sinhorario', horario=False)

    def test_ninguna_pantalla_muestra_datos_personales(self):
        paginas = [self.html('mega_monitoreo'), self.html('mega_alertas'), self.html('mega_lista'),
                   self.html('mega_ficha', self.alfa.pk)]
        for html in paginas:
            self.sin_secretos(html)
        self.assertEqual(valor(paginas[3], 'reclamos_abiertos'), '1')  # sí cuenta, pero sin mostrar el texto


class ConsultasAcotadasTests(BaseMonitoreo):
    def contar(self, nombre, *args, **params):
        cliente = Client()
        cliente.force_login(self.superadmin)
        with CaptureQueriesContext(connection) as contexto:
            respuesta = cliente.get(reverse(nombre, args=args), params)
        self.assertEqual(respuesta.status_code, 200)
        return len(contexto)

    def sembrar(self, cuantos):
        for _ in range(cuantos):
            n = next(_serie)
            empresa, _ = crear_negocio(f'mas{n}', horario=bool(n % 2), producto=bool(n % 3))
            pedido(empresa, 'anulada')
            confirmacion(pedido(empresa), 5)
            reclamo(pedido(empresa, 'completada'), hace=timedelta(days=4))
            dar_resena(empresa, 3)
            VisitaDia.objects.create(empresa=empresa, fecha=timezone.localdate(), origen='explorar', total=2)

    def test_monitoreo_y_alertas_no_crecen_con_el_numero_de_negocios(self):
        self.sembrar(2)
        antes = {n: self.contar(n) for n in ('mega_monitoreo', 'mega_alertas')}
        self.sembrar(10)
        for nombre, cantidad in antes.items():
            despues = self.contar(nombre)
            self.assertEqual(despues, cantidad, nombre)
            self.assertLessEqual(despues, 20, nombre)

    def test_la_ficha_tiene_consultas_acotadas(self):
        self.sembrar(6)
        self.assertLessEqual(self.contar('mega_ficha', self.alfa.pk), 30)
        antes = self.contar('mega_ficha', self.alfa.pk)
        self.sembrar(6)
        self.assertEqual(self.contar('mega_ficha', self.alfa.pk), antes)
