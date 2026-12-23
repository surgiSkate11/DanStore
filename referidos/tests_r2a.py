"""Referidos R2a (S9, S10): «Mis referidos» y «Mis premios» en Mi cuenta, aviso y correo de premio, visitas de la tienda.

Todo se prueba por las páginas públicas de la tienda (`tienda_publica`, `tienda_mi_cuenta`) y por la API pública de
emisión (`referidos.servicio.evaluar`). El correo se observa en `empresas.correos.enviar_correo_saas` (el envío real usa
SMTP, no el buzón de pruebas de Django). Los correos se mandan al confirmar la transacción (`on_commit`).
"""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.cache import cache, caches
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from clientes.models import CuentaCliente
from cupones import servicio as cupones
from cupones.models import Cupon
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from megasistema.models import VisitaDia

from . import servicio
from .configuracion import cambiar_estado
from .models import Referido
from .tests_r1b import CLAVE, Base

ENVIO = 'empresas.correos.enviar_correo_saas'
HTTPS = override_settings(CSRF_TRUSTED_ORIGINS=['https://tienda.example.com'])


def fecha(momento):
    return timezone.localtime(momento).strftime('%d/%m/%Y')


class BaseR2a(Base):
    def setUp(self):
        super().setUp()
        caches['ratelimit'].clear()
        cache.clear()
        self.programa(self.nivel(nombre='Amigo Fiel', evento='verificacion', cantidad=2, tipo_premio='descuento_fijo',
                                 valor='5', productos=[]), dias_liberacion=2)
        self.url = reverse('tienda_mi_cuenta', args=[self.empresa.slug])

    def ingresar(self, cuenta=None):
        cuenta = cuenta or self.referidor
        cliente = Client()
        cliente.post(reverse('tienda_ingresar', args=[cuenta.empresa.slug]),
                     {'usuario': cuenta.cedula, 'password': CLAVE})
        return cliente

    def verificar_correo(self, cuenta=None):
        cuenta = cuenta or self.referidor
        CuentaCliente.objects.filter(pk=cuenta.pk).update(email_verificado_en=timezone.now())
        cuenta.refresh_from_db()
        return cuenta

    def ganar_premio(self, cuenta=None):
        """Emite el premio del nivel (2 verificaciones) por la API pública y devuelve el cupón nuevo."""
        cuenta = cuenta or self.referidor
        self.referir(referidor=cuenta, verificado_hace_dias=5)
        self.referir(referidor=cuenta, verificado_hace_dias=5)
        with self.captureOnCommitCallbacks(execute=False):
            nuevos = servicio.evaluar(cuenta)
        self.assertEqual(len(nuevos), 1)
        return nuevos[0]

    def premio(self, cuenta=None, **extra):
        datos = dict(origen='referido', descripcion='Premio de prueba', tipo='descuento_fijo', valor=3, dias=10)
        datos.update(extra)
        return cupones.emitir(self.empresa, cuenta or self.referidor, **datos)[0]


# ── Visitas de la tienda propia (una línea en `tienda_publica`) ─────────────────────────────────────────────────

class VisitasTiendaTests(BaseR2a):
    def visitante(self):
        cliente = Client(REMOTE_ADDR='10.9.8.7')
        sesion = cliente.session
        sesion['otra_cosa'] = 1
        sesion.save()
        return cliente

    def abrir(self, cliente, empresa=None):
        respuesta = cliente.get(reverse('tienda_publica', args=[(empresa or self.empresa).slug]))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def total(self, empresa):
        return sum(VisitaDia.objects.filter(empresa=empresa).values_list('total', flat=True))

    def test_una_visita_cuenta_una_vez_por_sesion_y_dia_y_la_pagina_se_muestra(self):
        cliente = self.visitante()
        respuesta = self.abrir(cliente)
        self.abrir(cliente)
        self.abrir(cliente)
        self.assertContains(respuesta, self.empresa.nombre)
        fila = VisitaDia.objects.get(empresa=self.empresa)
        self.assertEqual((fila.origen, fila.fecha, fila.total), ('directo', timezone.localdate(), 1))
        self.assertEqual(VisitaDia.objects.count(), 1)

    def test_otra_sesion_suma_en_la_misma_fila_y_otra_tienda_cuenta_aparte(self):
        self.abrir(self.visitante())
        self.abrir(self.visitante())
        self.abrir(self.visitante(), self.otra)
        self.assertEqual((self.total(self.empresa), self.total(self.otra)), (2, 1))
        self.assertEqual(VisitaDia.objects.filter(empresa=self.empresa).count(), 1)

    def test_una_tienda_suspendida_no_cuenta_visitas(self):
        self.empresa.activa = False
        self.empresa.save(update_fields=['activa'])
        respuesta = self.visitante().get(reverse('tienda_publica', args=[self.empresa.slug]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_sin_sesion_la_pagina_se_muestra_y_no_se_crea_ninguna_visita(self):
        respuesta = self.abrir(Client())
        self.assertContains(respuesta, self.empresa.nombre)
        self.assertEqual(VisitaDia.objects.count(), 0)


# ── «Mis referidos» ─────────────────────────────────────────────────────────────────────────────────────────────

class MisReferidosTests(BaseR2a):
    def test_muestra_el_enlace_el_qr_local_y_el_progreso_por_nivel(self):
        self.referir(verificado_hace_dias=5)
        respuesta = self.ingresar().get(self.url)
        codigo = servicio.codigo_de(self.referidor)
        self.assertContains(respuesta, 'Mis referidos')
        self.assertContains(respuesta, f'http://testserver/tienda/{self.empresa.slug}/r/{codigo}/')
        self.assertContains(respuesta, 'vendor/qrcodejs-1.0.0/qrcode.min.js')
        self.assertContains(respuesta, 'Amigo Fiel')
        self.assertContains(respuesta, '1 de 2')
        self.assertContains(respuesta, 'Pendiente')
        self.assertContains(respuesta, 'Invita a 2 amigos que verifiquen su cuenta y gana un descuento de $5.00.')
        self.assertNotContains(respuesta, 'Logrado')
        self.assertNotContains(respuesta, 'https://api.qrserver.com')

    def test_un_nivel_alcanzado_se_muestra_logrado(self):
        self.ganar_premio()
        respuesta = self.ingresar().get(self.url)
        self.assertContains(respuesta, '2 de 2')
        self.assertContains(respuesta, 'Logrado')
        self.assertNotContains(respuesta, 'Pendiente')

    def test_los_referidos_en_revision_se_cuentan_aparte_y_no_avanzan_el_nivel(self):
        referido = self.referir(verificado_hace_dias=5)
        Referido.objects.filter(pk=referido.pk).update(estado='en_revision', motivo='Mismo dispositivo')
        respuesta = self.ingresar().get(self.url)
        self.assertContains(respuesta, '0 de 2')
        self.assertContains(respuesta, 'En revisión: 1')
        self.assertNotContains(respuesta, 'Mismo dispositivo')  # el motivo es del dueño, no del cliente

    def test_con_el_programa_pausado_no_hay_mis_referidos_ni_enlace(self):
        cambiar_estado(self.empresa, 'pausar')
        respuesta = self.ingresar().get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Mis referidos')
        self.assertNotContains(respuesta, '/r/')
        self.assertNotContains(respuesta, 'Amigo Fiel')

    def test_sin_el_modulo_referidos_en_el_plan_no_se_muestra_nada(self):
        empresa, _ = crear_empresa_con_dueno('r2a-sin-modulo', plan=plan_con_modulos('ventas', 'tienda', 'clientes'))
        cuenta = self.cuenta('Sin Modulo', empresa)
        respuesta = self.ingresar(cuenta).get(reverse('tienda_mi_cuenta', args=[empresa.slug]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Mis referidos')
        self.assertNotContains(respuesta, 'Mis premios')

    def test_cada_cliente_ve_solo_su_progreso(self):
        otro = self.cuenta('Otro Cliente')
        self.referir(referidor=self.referidor, verificado_hace_dias=5)
        propio = self.ingresar().get(self.url)
        ajeno = self.ingresar(otro).get(self.url)
        self.assertContains(propio, '1 de 2')
        self.assertContains(ajeno, '0 de 2')
        self.assertNotContains(ajeno, servicio.codigo_de(self.referidor))

    def test_un_cliente_de_otra_tienda_no_entra_en_esta(self):
        ajena = self.cuenta('Olga Otra', self.otra)
        cliente = self.ingresar(ajena)
        respuesta = cliente.get(self.url)
        self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]),
                             fetch_redirect_response=False)

    def test_abrir_mi_cuenta_no_cambia_ningun_dato(self):
        self.referir(verificado_hace_dias=5)
        antes = (Referido.objects.count(), Cupon.objects.count())
        self.ingresar().get(self.url)
        self.assertEqual((Referido.objects.count(), Cupon.objects.count()), antes)


# ── «Mis premios» ───────────────────────────────────────────────────────────────────────────────────────────────

class MisPremiosTests(BaseR2a):
    def test_un_premio_disponible_muestra_estado_vencimiento_qr_y_codigo_de_respaldo(self):
        cupon = self.ganar_premio()
        respuesta = self.ingresar().get(self.url)
        self.assertContains(respuesta, 'Mis premios')
        self.assertContains(respuesta, cupon.descripcion)
        self.assertContains(respuesta, 'Disponible')
        self.assertContains(respuesta, f'Vence el {fecha(cupon.vence_en)}')
        self.assertContains(respuesta, 'Canjear en el local')
        self.assertContains(respuesta, f'data-qr="{cupon.payload_qr}"')
        self.assertContains(respuesta, f'Código de respaldo: <strong>{cupon.codigo_corto}</strong>', html=False)
        self.assertContains(respuesta, 'vendor/qrcodejs-1.0.0/qrcode.min.js')

    def test_el_qr_del_premio_lo_valida_el_servidor_de_la_misma_tienda_y_no_trae_datos_personales(self):
        cupon = self.ganar_premio()
        respuesta = self.ingresar().get(self.url)
        contenido = respuesta.content.decode()
        marca = 'data-qr="'
        qr = contenido[contenido.index(marca) + len(marca):].split('"', 1)[0]
        self.assertEqual(cupones.buscar_para_canje(self.empresa, qr), cupon)
        with self.assertRaises(cupones.CuponError):
            cupones.buscar_para_canje(self.otra, qr)
        for dato in (self.referidor.nombre, self.referidor.cedula, self.referidor.email, 'Amigo Fiel', '5.00'):
            self.assertNotIn(dato, qr)

    def test_canjeado_vencido_y_anulado_se_muestran_sin_qr(self):
        canjeado = self.premio(descripcion='Premio canjeado')
        vencido = self.premio(descripcion='Premio vencido')
        anulado = self.premio(descripcion='Premio anulado')
        Cupon.objects.filter(pk=canjeado.pk).update(estado='canjeado', canjeado_en=timezone.now(), canal_canje='caja')
        Cupon.objects.filter(pk=vencido.pk).update(vence_en=timezone.now() - timedelta(days=1))  # sin marcar aún
        Cupon.objects.filter(pk=anulado.pk).update(estado='anulado')
        respuesta = self.ingresar().get(self.url)
        for texto in ('Premio canjeado', 'Premio vencido', 'Premio anulado', 'Canjeado', 'Vencido', 'Anulado'):
            self.assertContains(respuesta, texto)
        self.assertNotContains(respuesta, 'Disponible')
        self.assertNotContains(respuesta, 'data-qr=')
        self.assertNotContains(respuesta, 'Canjear en el local')

    def test_un_premio_ya_ganado_sigue_visible_si_el_programa_se_pausa(self):
        cupon = self.ganar_premio()
        cambiar_estado(self.empresa, 'pausar')
        respuesta = self.ingresar().get(self.url)
        self.assertContains(respuesta, cupon.descripcion)
        self.assertContains(respuesta, f'data-qr="{cupon.payload_qr}"')
        self.assertNotContains(respuesta, 'Mis referidos')

    def test_sin_premios_y_con_el_programa_activo_invita_a_ganar_el_primero(self):
        respuesta = self.ingresar().get(self.url)
        self.assertContains(respuesta, 'Mis premios')
        self.assertContains(respuesta, 'Todavía no tienes premios. Invita a tus amigos para ganarlos.')

    def test_sin_premios_y_con_el_programa_pausado_no_hay_seccion(self):
        cambiar_estado(self.empresa, 'pausar')
        respuesta = self.ingresar().get(self.url)
        self.assertNotContains(respuesta, 'Mis premios')

    def test_solo_se_ven_los_premios_propios_de_esta_tienda(self):
        propio = self.premio(descripcion='Premio de Rita')
        otro = self.cuenta('Otro Cliente')
        ajeno_misma_tienda = self.premio(otro, descripcion='Premio de Otro')
        cuenta_otra = self.cuenta('Olga Otra', self.otra)
        ajeno_otra_tienda = cupones.emitir(self.otra, cuenta_otra, origen='referido', descripcion='Premio de Olga',
                                           tipo='descuento_fijo', valor=2, dias=5)[0]
        respuesta = self.ingresar().get(self.url)
        self.assertContains(respuesta, 'Premio de Rita')
        for cupon, texto in ((ajeno_misma_tienda, 'Premio de Otro'), (ajeno_otra_tienda, 'Premio de Olga')):
            self.assertNotContains(respuesta, texto)
            self.assertNotContains(respuesta, cupon.payload_qr)
            self.assertNotContains(respuesta, cupon.codigo_corto)
        self.assertContains(respuesta, propio.payload_qr)

    def test_los_cupones_manuales_del_dueno_no_son_premios_de_referidos(self):
        self.premio(origen='manual', descripcion='Regalo del dueño')
        respuesta = self.ingresar().get(self.url)
        self.assertNotContains(respuesta, 'Regalo del dueño')

    def test_sin_sesion_no_hay_premios_y_se_va_al_ingreso(self):
        self.premio()
        respuesta = Client().get(self.url)
        self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.empresa.slug]),
                             fetch_redirect_response=False)

    def test_ver_los_premios_no_cambia_su_estado(self):
        cupon = self.ganar_premio()
        antes = Cupon.objects.filter(pk=cupon.pk).values('estado', 'canjeado_en', 'vence_en').get()
        self.ingresar().get(self.url)
        self.assertEqual(Cupon.objects.filter(pk=cupon.pk).values('estado', 'canjeado_en', 'vence_en').get(), antes)


# ── Aviso en la página y correo de premio (S10) ─────────────────────────────────────────────────────────────────

@HTTPS
class AvisoYCorreoTests(BaseR2a):
    def setUp(self):
        super().setUp()
        self.verificar_correo()
        parche = mock.patch(ENVIO, return_value=1)
        self.envio = parche.start()
        self.addCleanup(parche.stop)

    def evaluar(self, cuenta=None):
        with self.captureOnCommitCallbacks(execute=True):
            return servicio.evaluar(cuenta or self.referidor)

    def preparar(self):
        self.referir(verificado_hace_dias=5)
        self.referir(verificado_hace_dias=5)

    def test_al_ganar_el_premio_sale_un_correo_sin_imagenes_con_boton_a_mi_cuenta(self):
        self.preparar()
        nuevos = self.evaluar()
        self.assertEqual(len(nuevos), 1)
        self.assertEqual(self.envio.call_count, 1)
        asunto, texto, destinatarios = self.envio.call_args.args
        html = self.envio.call_args.kwargs['html_message']
        self.assertEqual(destinatarios, [self.referidor.email])
        self.assertEqual(asunto, f'¡Rita, ganaste un premio en {self.empresa.nombre}!')
        self.assertIn(nuevos[0].descripcion, texto)
        self.assertIn(fecha(nuevos[0].vence_en), texto)
        boton = f'https://tienda.example.com/tienda/{self.empresa.slug}/mi-cuenta/'
        self.assertIn(f'href="{boton}"', html)
        self.assertIn('Ver mi premio', html)
        self.assertNotIn('<img', html)
        for secreto in (nuevos[0].token, nuevos[0].codigo_corto, nuevos[0].payload_qr):
            self.assertNotIn(secreto, texto + html)  # el correo no lleva el QR ni los códigos

    def test_el_correo_espera_a_que_se_confirme_la_transaccion(self):
        self.preparar()
        with self.captureOnCommitCallbacks(execute=False) as pendientes:
            servicio.evaluar(self.referidor)
        self.assertEqual(self.envio.call_count, 0)
        for callback in pendientes:
            callback()
        self.assertEqual(self.envio.call_count, 1)

    def test_evaluar_de_nuevo_no_vuelve_a_mandar_el_correo(self):
        self.preparar()
        self.evaluar()
        self.assertEqual(self.evaluar(), [])
        self.evaluar()
        self.assertEqual(self.envio.call_count, 1)
        self.assertEqual(Cupon.objects.filter(cuenta=self.referidor).count(), 1)

    def test_procesar_premios_no_repite_el_correo_de_premio(self):
        self.preparar()
        self.evaluar()
        with self.captureOnCommitCallbacks(execute=True):
            call_command('procesar_premios', '--empresa', self.empresa.slug, stdout=StringIO())
            call_command('procesar_premios', '--empresa', self.empresa.slug, stdout=StringIO())
        asuntos = [llamada.args[0] for llamada in self.envio.call_args_list]
        self.assertEqual(sum('ganaste un premio' in a for a in asuntos), 1)

    def test_otros_premios_mandan_su_propio_correo_a_su_dueno(self):
        otro = self.verificar_correo(self.cuenta('Otro Cliente'))
        self.preparar()
        self.referir(referidor=otro, verificado_hace_dias=5)
        self.referir(referidor=otro, verificado_hace_dias=5)
        self.evaluar()
        self.evaluar(otro)
        destinatarios = sorted(llamada.args[2][0] for llamada in self.envio.call_args_list)
        self.assertEqual(destinatarios, sorted([self.referidor.email, otro.email]))

    def test_sin_correo_verificado_no_sale_el_correo_pero_el_premio_y_el_aviso_si(self):
        CuentaCliente.objects.filter(pk=self.referidor.pk).update(email_verificado_en=None)
        self.referidor.refresh_from_db()
        self.preparar()
        nuevos = self.evaluar()
        self.assertEqual(len(nuevos), 1)
        self.assertEqual(self.envio.call_count, 0)
        self.assertContains(self.ingresar().get(self.url), '¡Ganaste un premio!')

    def test_un_fallo_del_correo_no_rompe_la_emision_ni_el_aviso(self):
        self.envio.side_effect = OSError('smtp caído')
        self.preparar()
        with self.assertLogs('empresas.correos', 'ERROR'):
            nuevos = self.evaluar()
        self.assertEqual(len(nuevos), 1)
        self.assertEqual(Cupon.objects.get(pk=nuevos[0].pk).estado, 'disponible')
        self.assertEqual(self.evaluar(), [])
        self.assertContains(self.ingresar().get(self.url), '¡Ganaste un premio!')

    def test_la_plantilla_del_superadmin_manda_sobre_el_texto_de_fabrica(self):
        from empresas.models import PlantillaCorreo
        PlantillaCorreo.objects.create(clave='premio_ganado', asunto='Felicidades {nombre}', cuerpo='Premio: {premio}',
                                       texto_boton='Abrir')
        self.preparar()
        self.evaluar()
        self.assertEqual(self.envio.call_args.args[0], 'Felicidades Rita')
        self.assertIn('Abrir', self.envio.call_args.kwargs['html_message'])

    def test_el_aviso_de_la_pagina_se_muestra_una_sola_vez(self):
        self.preparar()
        cupon = self.evaluar()[0]
        cliente = self.ingresar()
        primera = cliente.get(self.url)
        self.assertContains(primera, f'¡Ganaste un premio! {cupon.descripcion}.')
        self.assertContains(primera, f'Vence el {fecha(cupon.vence_en)}.')
        segunda = cliente.get(self.url)
        self.assertNotContains(segunda, '¡Ganaste un premio!')
        self.assertContains(segunda, cupon.descripcion)  # el premio sigue en «Mis premios»
        self.assertIsNotNone(Cupon.objects.get(pk=cupon.pk).aviso_visto_en)

    def test_el_aviso_es_solo_de_su_dueno_y_espera_hasta_que_lo_abre(self):
        otro = self.cuenta('Otro Cliente')
        self.preparar()
        cupon = self.evaluar()[0]
        ajeno = self.ingresar(otro).get(self.url)
        self.assertNotContains(ajeno, '¡Ganaste un premio!')
        self.assertIsNone(Cupon.objects.get(pk=cupon.pk).aviso_visto_en)
        self.assertContains(self.ingresar().get(self.url), '¡Ganaste un premio!')

    def test_un_premio_nuevo_vuelve_a_avisar_y_el_anterior_no(self):
        self.preparar()
        self.evaluar()
        cliente = self.ingresar()
        cliente.get(self.url)
        self.premio(descripcion='Segundo premio')
        respuesta = cliente.get(self.url)
        self.assertContains(respuesta, '¡Ganaste un premio! Segundo premio.')
        self.assertEqual(respuesta.content.decode().count('¡Ganaste un premio!'), 1)

    def test_un_premio_vencido_o_canjeado_no_genera_aviso(self):
        cupon = self.premio(descripcion='Premio viejo')
        Cupon.objects.filter(pk=cupon.pk).update(vence_en=timezone.now() - timedelta(days=1))
        respuesta = self.ingresar().get(self.url)
        self.assertNotContains(respuesta, '¡Ganaste un premio!')
