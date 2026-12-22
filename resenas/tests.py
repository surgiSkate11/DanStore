"""P3 · T1 (S1-S4 de odd/tasks/resenas.md): reseñas de la tienda online.

Todo se prueba por la interfaz pública (cliente de pruebas): quién puede reseñar, la moderación del dueño y lo
que ve el público. Cada rechazo comprueba además que la base queda sin cambios.
"""
from django.contrib.auth.models import User
from django.core.cache import caches
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from clientes.cuentas import crear_cuenta
from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
from ventas.models import RegistroAuditoria, Venta

from .models import Resena

CLAVE = 'Clave-segura-123'
MENSAJE_GRACIAS = '¡Gracias por tu reseña! Ya se muestra en la tienda.'
MENSAJE_NO_RECIBIDO = 'Solo puedes reseñar un pedido que ya recibiste.'
MENSAJE_YA_RESENADA = 'Este pedido ya tiene tu reseña.'
MENSAJE_ESTRELLAS = 'Elige entre 1 y 5 estrellas.'
MENSAJE_COMENTARIO_LARGO = 'El comentario no puede pasar de 1000 caracteres.'
MENSAJE_OCULTADA = 'Reseña ocultada: ya no se muestra en la tienda.'
MENSAJE_MOSTRADA = 'Reseña publicada de nuevo en la tienda.'
ESTADOS_NO_RECIBIDOS = ('pendiente_pago', 'pagado', 'en_preparacion', 'listo', 'en_camino', 'anulada')


# El hash por defecto tarda segundos en esta máquina; para estas pruebas basta uno rápido.
@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class Base(TestCase):
    """Dos tiendas con su dueño; en la A, la cuenta de Ana con un pedido completado y la de Beto con otro."""

    def setUp(self):
        caches['ratelimit'].clear()
        self.addCleanup(caches['ratelimit'].clear)
        self.tienda, self.dueno = crear_empresa_con_dueno('tienda-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('tienda-b')
        self.ana = crear_cuenta(self.tienda, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        self.beto = crear_cuenta(self.tienda, 'Beto Ruiz', '0997654321', 'beto@example.com', CLAVE, cedula='1102030405')
        self.cora = crear_cuenta(self.otra, 'Cora Díaz', '0990000001', 'cora@example.com', CLAVE, cedula='0909090909')
        self.venta = self.crear_venta(self.tienda, self.ana)
        self.venta_beto = self.crear_venta(self.tienda, self.beto)
        self.venta_cora = self.crear_venta(self.otra, self.cora)

    def crear_venta(self, empresa, cuenta, estado='completada'):
        cliente = Cliente.objects.create(nombre=cuenta.nombre, ruc_cedula=f'C{Cliente.objects.count()}{cuenta.pk}x')
        return Venta.objects.create(empresa=empresa, cliente=cliente, cuenta_cliente=cuenta, estado=estado,
                                    canal='tienda')

    def sesion(self, cuenta):
        cliente = Client()
        respuesta = cliente.post(reverse('tienda_ingresar', args=[cuenta.empresa.slug]),
                                 {'usuario': cuenta.email, 'password': CLAVE})
        self.assertEqual(respuesta.status_code, 302)
        return cliente

    def url_resenar(self, venta, empresa=None):
        return reverse('resena_crear', args=[(empresa or venta.empresa).slug, venta.token])

    def resenar(self, cliente, venta, estrellas='5', comentario='Muy rico todo', empresa=None):
        return cliente.post(self.url_resenar(venta, empresa), {'estrellas': estrellas, 'comentario': comentario})

    def crear_resena(self, venta, estrellas=5, comentario='Excelente', visible=True):
        return Resena.objects.create(empresa=venta.empresa, cuenta=venta.cuenta_cliente, venta=venta,
                                     estrellas=estrellas, comentario=comentario, visible=visible)

    def estado_de_la_base(self):
        return list(Resena.objects.order_by('pk').values())

    def mensajes(self, respuesta):
        return [str(m) for m in respuesta.context['messages']] if respuesta.context else []


class ModeloTests(Base):
    def test_una_sola_resena_por_pedido(self):
        self.crear_resena(self.venta)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.crear_resena(self.venta, estrellas=3)
        self.assertEqual(Resena.objects.count(), 1)

    def test_las_estrellas_fuera_de_1_a_5_no_se_guardan_ni_a_la_fuerza(self):
        for estrellas in (0, 6):
            with self.subTest(estrellas=estrellas), self.assertRaises(IntegrityError), transaction.atomic():
                Resena.objects.filter(pk=self.crear_resena(self.venta, estrellas=3).pk).update(estrellas=estrellas)
            Resena.objects.all().delete()
        self.assertEqual(Resena.objects.count(), 0)

    def test_nace_visible_y_la_empresa_sale_de_la_venta(self):
        resena = self.crear_resena(self.venta)
        self.assertTrue(resena.visible)
        self.assertEqual(resena.empresa_id, self.venta.empresa_id)
        self.assertEqual(resena.cuenta_id, self.ana.pk)


class ResenarTests(Base):
    def test_quien_recibio_el_pedido_lo_resena_y_se_publica_al_instante(self):
        cliente = self.sesion(self.ana)
        respuesta = self.resenar(cliente, self.venta, '4', 'Llegó calientito')
        self.assertRedirects(respuesta, reverse('tienda_mis_pedidos', args=[self.tienda.slug]))
        resena = Resena.objects.get()
        self.assertEqual((resena.empresa, resena.cuenta, resena.venta), (self.tienda, self.ana, self.venta))
        self.assertEqual((resena.estrellas, resena.comentario, resena.visible), (4, 'Llegó calientito', True))
        pagina = Client().get(reverse('tienda_publica', args=[self.tienda.slug]))
        self.assertContains(pagina, 'Llegó calientito')

    def test_confirma_con_un_mensaje_en_espanol(self):
        cliente = self.sesion(self.ana)
        respuesta = cliente.post(self.url_resenar(self.venta), {'estrellas': '5', 'comentario': ''}, follow=True)
        self.assertContains(respuesta, MENSAJE_GRACIAS)

    def test_el_comentario_es_opcional(self):
        self.resenar(self.sesion(self.ana), self.venta, '3', '   ')
        self.assertEqual(Resena.objects.get().comentario, '')

    def test_el_comentario_se_guarda_sin_espacios_sobrantes(self):
        self.resenar(self.sesion(self.ana), self.venta, '5', '  Bien  ')
        self.assertEqual(Resena.objects.get().comentario, 'Bien')

    def test_sin_sesion_no_crea_nada_y_manda_a_ingresar(self):
        respuesta = self.resenar(Client(), self.venta)
        self.assertRedirects(respuesta, reverse('tienda_ingresar', args=[self.tienda.slug]))
        self.assertEqual(Resena.objects.count(), 0)

    def test_una_cuenta_desactivada_tampoco_puede(self):
        cliente = self.sesion(self.ana)
        type(self.ana).objects.filter(pk=self.ana.pk).update(activa=False)
        self.resenar(cliente, self.venta)
        self.assertEqual(Resena.objects.count(), 0)

    def test_el_pedido_de_otra_cuenta_de_la_misma_tienda_da_404_y_no_crea_nada(self):
        respuesta = self.resenar(self.sesion(self.ana), self.venta_beto)
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(Resena.objects.count(), 0)

    def test_el_pedido_de_otra_tienda_no_se_puede_reseñar(self):
        # Con la sesión de Cora (tienda B) sobre un pedido de Ana (tienda A), en cualquiera de las dos direcciones.
        cora = self.sesion(self.cora)
        self.assertEqual(self.resenar(cora, self.venta, empresa=self.otra).status_code, 404)
        self.assertEqual(self.resenar(cora, self.venta).status_code, 302)  # en la tienda A Cora no ingresó
        # Con la sesión de Ana (solo tienda A) apuntando a la tienda B.
        ana = self.sesion(self.ana)
        self.assertRedirects(self.resenar(ana, self.venta_cora), reverse('tienda_ingresar', args=[self.otra.slug]))
        self.assertEqual(self.resenar(ana, self.venta_cora, empresa=self.tienda).status_code, 404)
        self.assertEqual(Resena.objects.count(), 0)

    def test_un_pedido_que_no_esta_completado_no_se_resena(self):
        cliente = self.sesion(self.ana)
        for estado in ESTADOS_NO_RECIBIDOS:
            with self.subTest(estado=estado):
                Venta.objects.filter(pk=self.venta.pk).update(estado=estado)
                antes = self.estado_de_la_base()
                respuesta = cliente.post(self.url_resenar(self.venta), {'estrellas': '5', 'comentario': 'x'},
                                         follow=True)
                self.assertContains(respuesta, MENSAJE_NO_RECIBIDO)
                self.assertEqual(self.estado_de_la_base(), antes)
        self.assertEqual(Resena.objects.count(), 0)

    def test_un_pedido_ya_reseñado_no_se_resena_otra_vez_ni_cambia_la_primera(self):
        cliente = self.sesion(self.ana)
        self.resenar(cliente, self.venta, '5', 'Primera')
        antes = self.estado_de_la_base()
        respuesta = cliente.post(self.url_resenar(self.venta), {'estrellas': '1', 'comentario': 'Segunda'},
                                 follow=True)
        self.assertContains(respuesta, MENSAJE_YA_RESENADA)
        self.assertEqual(self.estado_de_la_base(), antes)

    def test_estrellas_fuera_de_1_a_5_o_ilegibles_no_crean_nada(self):
        cliente = self.sesion(self.ana)
        for estrellas in ('0', '6', '-1', '', 'abc', '3.5', '99999999999999999999'):
            with self.subTest(estrellas=estrellas):
                respuesta = cliente.post(self.url_resenar(self.venta), {'estrellas': estrellas, 'comentario': 'x'},
                                         follow=True)
                self.assertContains(respuesta, MENSAJE_ESTRELLAS)
                self.assertEqual(Resena.objects.count(), 0)

    def test_sin_el_campo_de_estrellas_no_crea_nada(self):
        respuesta = self.sesion(self.ana).post(self.url_resenar(self.venta), {'comentario': 'x'}, follow=True)
        self.assertContains(respuesta, MENSAJE_ESTRELLAS)
        self.assertEqual(Resena.objects.count(), 0)

    def test_un_comentario_de_mas_de_1000_caracteres_no_crea_nada(self):
        cliente = self.sesion(self.ana)
        respuesta = cliente.post(self.url_resenar(self.venta), {'estrellas': '5', 'comentario': 'a' * 1001},
                                 follow=True)
        self.assertContains(respuesta, MENSAJE_COMENTARIO_LARGO)
        self.assertEqual(Resena.objects.count(), 0)
        self.resenar(cliente, self.venta, '5', 'a' * 1000)
        self.assertEqual(len(Resena.objects.get().comentario), 1000)

    def test_solo_acepta_post(self):
        cliente = self.sesion(self.ana)
        self.assertEqual(cliente.get(self.url_resenar(self.venta)).status_code, 405)
        self.assertEqual(Resena.objects.count(), 0)

    def test_exige_el_token_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.post(reverse('tienda_ingresar', args=[self.tienda.slug]), {'usuario': 'ana@example.com',
                                                                            'password': CLAVE})
        respuesta = cliente.post(self.url_resenar(self.venta), {'estrellas': '5', 'comentario': 'x'})
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(Resena.objects.count(), 0)

    def test_una_tienda_cerrada_responde_404_y_no_crea_nada(self):
        cliente = self.sesion(self.ana)
        plan = plan_con_modulos('ventas', nombre='Sin tienda')
        self.tienda.suscripcion.plan = plan
        self.tienda.suscripcion.save()
        self.assertEqual(self.resenar(cliente, self.venta).status_code, 404)
        self.assertEqual(Resena.objects.count(), 0)


class MisPedidosTests(Base):
    def url(self, empresa=None):
        return reverse('tienda_mis_pedidos', args=[(empresa or self.tienda).slug])

    def test_sin_sesion_manda_a_ingresar(self):
        self.assertRedirects(Client().get(self.url()), reverse('tienda_ingresar', args=[self.tienda.slug]))

    def test_solo_muestra_los_pedidos_de_mi_cuenta(self):
        respuesta = self.sesion(self.ana).get(self.url())
        # La numeración es por empresa (FAC-000001 existe en cada tienda): se distingue por el token del pedido.
        self.assertContains(respuesta, self.url_resenar(self.venta))
        for ajeno in (self.venta_beto, self.venta_cora):
            self.assertNotContains(respuesta, str(ajeno.token))
        self.assertNotContains(respuesta, self.venta_beto.numero_factura)
        self.assertContains(respuesta, 'Mis pedidos')

    def test_ofrece_reseñar_solo_un_pedido_completado_sin_reseña(self):
        otro = self.crear_venta(self.tienda, self.ana, estado='en_camino')
        respuesta = self.sesion(self.ana).get(self.url())
        self.assertContains(respuesta, self.url_resenar(self.venta))
        self.assertNotContains(respuesta, self.url_resenar(otro))
        self.assertContains(respuesta, 'csrfmiddlewaretoken')

    def test_un_pedido_ya_reseñado_muestra_la_reseña_y_no_el_formulario(self):
        self.crear_resena(self.venta, 4, 'Todo bien')
        respuesta = self.sesion(self.ana).get(self.url())
        self.assertContains(respuesta, 'Tu reseña')
        self.assertContains(respuesta, 'Todo bien')
        self.assertNotContains(respuesta, self.url_resenar(self.venta))

    def test_la_cuenta_de_otra_tienda_no_entra_aqui(self):
        self.assertRedirects(self.sesion(self.cora).get(self.url()), reverse('tienda_ingresar', args=[self.tienda.slug]))

    def test_la_tienda_publica_enlaza_a_mis_pedidos_solo_con_sesion(self):
        publica = reverse('tienda_publica', args=[self.tienda.slug])
        self.assertContains(self.sesion(self.ana).get(publica), self.url())
        self.assertNotContains(Client().get(publica), self.url())


class PanelDelDuenoTests(Base):
    def setUp(self):
        super().setUp()
        self.resena = self.crear_resena(self.venta, 5, 'De la tienda A')
        self.resena_otra = self.crear_resena(self.venta_cora, 2, 'De la tienda B')
        self.url_lista = reverse('lista_resenas')

    def dueno_en_sesion(self, usuario=None):
        cliente = Client()
        cliente.force_login(usuario or self.dueno)
        return cliente

    def empleado(self, permisos, modulo='tienda'):
        cargo = RolEmpresa.objects.create(empresa=self.tienda, nombre='Encargado', permisos_detallados=permisos)
        cargo.modulos_permitidos.add(ModuloSaaS.objects.get_or_create(codigo=modulo, defaults={'nombre': modulo})[0])
        user = User.objects.create_user(username='empleado1', password=CLAVE)
        UserProfile.objects.update_or_create(user=user, defaults={'empresa': self.tienda, 'rol': 'employee',
                                                                  'cargo': cargo})
        return self.dueno_en_sesion(user)

    def url_alternar(self, resena):
        return reverse('resena_alternar', args=[resena.pk])

    # ── lista ──
    def test_el_dueno_ve_solo_las_reseñas_de_su_empresa(self):
        respuesta = self.dueno_en_sesion().get(self.url_lista)
        self.assertContains(respuesta, 'De la tienda A')
        self.assertNotContains(respuesta, 'De la tienda B')
        self.assertContains(respuesta, 'Ana')

    def test_la_lista_muestra_tambien_las_ocultas_para_poder_mostrarlas(self):
        Resena.objects.filter(pk=self.resena.pk).update(visible=False)
        respuesta = self.dueno_en_sesion().get(self.url_lista)
        self.assertContains(respuesta, 'De la tienda A')
        self.assertContains(respuesta, 'Oculta')

    def test_la_otra_empresa_ve_solo_las_suyas(self):
        respuesta = self.dueno_en_sesion(self.dueno_otra).get(self.url_lista)
        self.assertContains(respuesta, 'De la tienda B')
        self.assertNotContains(respuesta, 'De la tienda A')

    def test_sin_sesion_redirige_al_ingreso(self):
        respuesta = Client().get(self.url_lista)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('/login/', respuesta['Location'])

    def test_un_cliente_de_la_tienda_no_entra_al_panel(self):
        respuesta = self.sesion(self.ana).get(self.url_lista)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('/login/', respuesta['Location'])

    def test_un_empleado_con_permiso_de_editar_la_tienda_entra(self):
        self.assertEqual(self.empleado({'tienda': ['ver', 'editar']}).get(self.url_lista).status_code, 200)

    def test_un_empleado_sin_permiso_de_editar_la_tienda_recibe_403(self):
        self.assertEqual(self.empleado({'tienda': ['ver']}).get(self.url_lista).status_code, 403)

    def test_un_empleado_sin_el_modulo_tienda_recibe_403(self):
        self.assertEqual(self.empleado({'ventas': ['ver', 'editar']}, modulo='ventas').get(self.url_lista).status_code,
                         403)

    def test_si_el_plan_no_incluye_la_tienda_no_entra_ni_el_dueno(self):
        self.tienda.suscripcion.plan = plan_con_modulos('ventas', nombre='Sin tienda')
        self.tienda.suscripcion.save()
        respuesta = self.dueno_en_sesion().get(self.url_lista)
        self.assertRedirects(respuesta, reverse('dashboard_router'), fetch_redirect_response=False)

    # ── ocultar / mostrar ──
    def test_el_dueno_oculta_y_vuelve_a_mostrar_con_post(self):
        dueno = self.dueno_en_sesion()
        respuesta = dueno.post(self.url_alternar(self.resena), follow=True)
        self.assertRedirects(respuesta, self.url_lista)
        self.assertContains(respuesta, MENSAJE_OCULTADA)
        self.resena.refresh_from_db()
        self.assertFalse(self.resena.visible)
        respuesta = dueno.post(self.url_alternar(self.resena), follow=True)
        self.assertContains(respuesta, MENSAJE_MOSTRADA)
        self.resena.refresh_from_db()
        self.assertTrue(self.resena.visible)

    def test_ocultar_y_mostrar_deja_auditoria_de_su_empresa(self):
        dueno = self.dueno_en_sesion()
        dueno.post(self.url_alternar(self.resena))
        dueno.post(self.url_alternar(self.resena))
        registros = RegistroAuditoria.objects.filter(modelo='resena').order_by('id')
        self.assertEqual([r.accion for r in registros], ['resena_ocultada', 'resena_mostrada'])
        for registro in registros:
            self.assertEqual((registro.empresa, registro.usuario, registro.objeto_id),
                             (self.tienda, self.dueno, self.resena.pk))
        self.assertNotIn('Ana', str(registros[0].datos))  # nada personal en la auditoría

    def test_la_reseña_de_otra_empresa_da_404_y_no_cambia(self):
        antes = self.estado_de_la_base()
        respuesta = self.dueno_en_sesion().post(self.url_alternar(self.resena_otra))
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(self.estado_de_la_base(), antes)
        self.assertFalse(RegistroAuditoria.objects.filter(modelo='resena').exists())

    def test_sin_permiso_o_sin_sesion_no_cambia_nada(self):
        antes = self.estado_de_la_base()
        casos = [
            (Client(), 302),
            (self.sesion(self.ana), 302),
            (self.empleado({'tienda': ['ver']}), 403),
        ]
        for cliente, codigo in casos:
            with self.subTest(codigo=codigo):
                self.assertEqual(cliente.post(self.url_alternar(self.resena)).status_code, codigo)
                self.assertEqual(self.estado_de_la_base(), antes)
        self.assertFalse(RegistroAuditoria.objects.filter(modelo='resena').exists())

    def test_por_get_no_cambia_nada(self):
        antes = self.estado_de_la_base()
        self.assertEqual(self.dueno_en_sesion().get(self.url_alternar(self.resena)).status_code, 405)
        self.assertEqual(self.estado_de_la_base(), antes)

    def test_exige_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.dueno)
        self.assertEqual(cliente.post(self.url_alternar(self.resena)).status_code, 403)
        self.resena.refresh_from_db()
        self.assertTrue(self.resena.visible)

    # ── menú ──
    def test_el_menu_tiene_un_solo_enlace_y_marca_la_opcion(self):
        respuesta = self.dueno_en_sesion().get(self.url_lista)
        self.assertEqual(respuesta.content.decode().count(f'href="{self.url_lista}"'), 1)
        self.assertContains(respuesta, f'href="{self.url_lista}" aria-current="page"')

    def test_el_empleado_sin_permiso_de_editar_no_ve_el_enlace(self):
        respuesta = self.empleado({'tienda': ['ver']}).get(reverse('dashboard_router'), follow=True)
        self.assertNotContains(respuesta, f'href="{self.url_lista}"')


class TiendaPublicaTests(Base):
    def setUp(self):
        super().setUp()
        self.url = reverse('tienda_publica', args=[self.tienda.slug])
        venta_2 = self.crear_venta(self.tienda, self.ana)
        venta_3 = self.crear_venta(self.tienda, self.beto)
        self.crear_resena(self.venta, 5, 'Excelente pan')
        self.crear_resena(venta_2, 4, 'Bien')
        self.crear_resena(venta_3, 1, 'Comentario oculto', visible=False)
        self.crear_resena(self.venta_cora, 1, 'Opinión de otra tienda')

    def test_muestra_el_promedio_y_la_cantidad_solo_de_las_visibles_de_esta_tienda(self):
        respuesta = Client().get(self.url)
        self.assertContains(respuesta, '4.5')  # decimal con punto, como el resto de la tienda
        self.assertContains(respuesta, '2 reseñas')
        self.assertContains(respuesta, 'Excelente pan')
        self.assertContains(respuesta, 'Bien')

    def test_no_muestra_las_ocultas_ni_las_de_otra_tienda(self):
        respuesta = Client().get(self.url)
        self.assertNotContains(respuesta, 'Comentario oculto')
        self.assertNotContains(respuesta, 'Opinión de otra tienda')

    def test_ocultar_una_reseña_cambia_el_promedio_al_instante(self):
        Resena.objects.filter(comentario='Bien').update(visible=False)
        respuesta = Client().get(self.url)
        self.assertContains(respuesta, '1 reseña')
        self.assertNotContains(respuesta, '2 reseñas')

    def test_la_otra_tienda_muestra_solo_la_suya(self):
        respuesta = Client().get(reverse('tienda_publica', args=[self.otra.slug]))
        self.assertContains(respuesta, 'Opinión de otra tienda')
        self.assertNotContains(respuesta, 'Excelente pan')

    def test_el_comentario_se_escapa(self):
        Resena.objects.filter(comentario='Bien').update(comentario='<script>alert(1)</script><b>x</b>')
        respuesta = Client().get(self.url)
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;alert(1)&lt;/script&gt;')

    def test_solo_muestra_el_nombre_de_pila_nunca_datos_personales(self):
        respuesta = Client().get(self.url)
        self.assertContains(respuesta, 'Ana')
        for dato in ('Pérez', 'ana@example.com', '0102030405', '0991234567'):
            self.assertNotContains(respuesta, dato)

    def test_sin_reseñas_visibles_no_hay_seccion_de_opiniones(self):
        Resena.objects.update(visible=False)
        self.assertNotContains(Client().get(self.url), 'Opiniones de nuestros clientes')

    def test_una_tienda_suspendida_no_muestra_reseñas(self):
        self.tienda.suscripcion.plan = plan_con_modulos('ventas', nombre='Sin tienda')
        self.tienda.suscripcion.save()
        respuesta = Client().get(self.url)
        self.assertNotContains(respuesta, 'Excelente pan')

    def test_la_seccion_esta_en_espanol(self):
        self.assertContains(Client().get(self.url), 'Opiniones de nuestros clientes')


class ResumenTests(Base):
    def test_promedio_y_cantidad_por_empresa_solo_visibles(self):
        from .servicio import resumen
        self.assertEqual(resumen(self.tienda), {'promedio': None, 'cantidad': 0})
        self.crear_resena(self.venta, 5)
        self.crear_resena(self.venta_beto, 2, visible=False)
        self.crear_resena(self.venta_cora, 1)
        self.assertEqual(resumen(self.tienda), {'promedio': 5.0, 'cantidad': 1})
        self.assertEqual(resumen(self.otra), {'promedio': 1.0, 'cantidad': 1})
