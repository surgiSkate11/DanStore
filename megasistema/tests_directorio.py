"""Mega sistema F2 (S7 de odd/tasks/mega-m1.md): directorio público apagado (piloto cerrado).

Todo se prueba por el cliente de pruebas (lo que recibe cada rol) y por las funciones públicas
`directorio.visibles()` y `directorio.estado_horario()`.
"""
import re
from datetime import datetime, time, timedelta
from itertools import count

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from clientes.models import Cliente
from empresas.models import AjustesTienda, Empresa, HorarioAtencion
from empresas.modulos import tienda_abierta
from resenas.models import Resena
from usuarios.models import UserProfile
from ventas.models import Venta

from . import activacion, directorio
from .models import AjustesMega, CategoriaMega, FichaMega, escritura_del_servicio
from .tests import CLAVE, MD5, crear_negocio

AVISO_VISTA_PREVIA = 'Vista previa: el directorio está cerrado al público'
_serie = count(1)


def abrir_directorio(abierto=True):
    with escritura_del_servicio():  # el interruptor solo cambia con el servicio; la prueba lo fija directo
        AjustesMega.objects.update_or_create(pk=1, defaults={'publico': abierto})


def poner_horario(empresa, abierto):
    """Los 7 días abiertos las 24 h (`abierto=True`) o cerrados todos (`abierto=False`)."""
    for dia in range(7):
        HorarioAtencion.objects.update_or_create(empresa=empresa, dia_semana=dia, defaults={
            'abierto': abierto,
            'apertura': time(0, 0) if abierto else None,
            'cierre': time(23, 59, 59) if abierto else None})


def dar_resena(empresa, estrellas, visible=True):
    n = next(_serie)
    cuenta = crear_cuenta(empresa, f'Cliente {n}', '0991234567', f'c{n}-{empresa.slug}@example.com', CLAVE,
                          cedula=f'01{n:08d}')
    cliente = Cliente.objects.create(nombre=cuenta.nombre, ruc_cedula=f'R{n}')
    venta = Venta.objects.create(empresa=empresa, cliente=cliente, cuenta_cliente=cuenta,
                                 estado='completada', canal='tienda')
    return Resena.objects.create(empresa=empresa, cuenta=cuenta, venta=venta, estrellas=estrellas,
                                 comentario='Bien', visible=visible)


@override_settings(PASSWORD_HASHERS=MD5)
class BaseDirectorio(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superadmin = User.objects.create_superuser('super', 's@example.com', CLAVE)
        cls.comida = CategoriaMega.objects.create(nombre='Comida', slug='comida', orden=1)
        cls.ropa = CategoriaMega.objects.create(nombre='Ropa', slug='ropa', orden=2)
        cls.vieja = CategoriaMega.objects.create(nombre='Antigua', slug='antigua', activa=False)
        cls.alfa, cls.dueno_alfa = cls.activo('alfa', cls.comida, 'Pan <b>fresco</b> cada día')
        cls.empleado = User.objects.create_user('empleado_alfa', password=CLAVE)
        UserProfile.objects.update_or_create(
            user=cls.empleado, defaults={'empresa': cls.alfa, 'rol': 'employee'})

    @classmethod
    def activo(cls, slug, categoria=None, descripcion='', **kw):
        empresa, dueno = crear_negocio(slug, **kw)
        resultado = activacion.cambiar(empresa, cls.superadmin, True, 'Piloto')
        assert resultado.ok, resultado.mensaje
        FichaMega.objects.filter(empresa=empresa).update(categoria=categoria, descripcion_corta=descripcion)
        return empresa, dueno

    def ver(self, nombre, *args, usuario=None, **params):
        cliente = Client()
        if usuario:
            cliente.force_login(usuario)
        return cliente.get(reverse(nombre, args=args), params)

    def slugs(self, respuesta):
        html = respuesta.content.decode()
        return {s for s in Empresa.objects.values_list('slug', flat=True) if f'data-negocio="{s}"' in html}


class DirectorioCerradoTests(BaseDirectorio):
    def urls(self):
        return [reverse('explorar_inicio'), reverse('explorar_categoria', args=['comida']),
                reverse('explorar_negocio', args=['alfa']), reverse('explorar_negocio', args=['no-existe'])]

    def test_las_rutas_estan_bajo_explorar(self):
        self.assertEqual(reverse('explorar_inicio'), '/explorar/')
        self.assertEqual(reverse('explorar_categoria', args=['comida']), '/explorar/c/comida/')
        self.assertEqual(reverse('explorar_negocio', args=['alfa']), '/explorar/n/alfa/')

    def test_el_directorio_nace_apagado(self):
        self.assertFalse(AjustesMega.directorio_publico())

    def test_anonimo_recibe_404_en_todo_explorar(self):
        for url in self.urls():
            self.assertEqual(Client().get(url).status_code, 404, url)

    def test_cliente_de_la_tienda_recibe_404(self):
        cuenta = crear_cuenta(self.alfa, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        cliente = Client()
        sesion = cliente.session
        sesion[f'tienda_cliente_{self.alfa.pk}'] = cuenta.pk
        sesion.save()
        for url in self.urls():
            self.assertEqual(cliente.get(url).status_code, 404, url)

    def test_dueno_y_empleado_reciben_404(self):
        for usuario in (self.dueno_alfa, self.empleado):
            for url in self.urls():
                cliente = Client()
                cliente.force_login(usuario)
                self.assertEqual(cliente.get(url).status_code, 404, (usuario.username, url))

    def test_el_404_no_revela_si_el_negocio_existe(self):
        def sin_codigo(slug):  # la página 404 trae un código de referencia y un token CSRF distintos en cada petición
            html = Client().get(reverse('explorar_negocio', args=[slug])).content.decode()
            html = re.sub(r'<strong>[0-9A-F]{8}</strong>', '', html)
            return re.sub(r'value="[A-Za-z0-9]{64}"', 'value=""', html)  # token CSRF
        self.assertEqual(sin_codigo('alfa'), sin_codigo('no-existe'))

    def test_superadmin_lo_ve_con_el_aviso_de_vista_previa(self):
        for nombre, args in (('explorar_inicio', []), ('explorar_categoria', ['comida']),
                             ('explorar_negocio', ['alfa'])):
            respuesta = self.ver(nombre, *args, usuario=self.superadmin)
            self.assertEqual(respuesta.status_code, 200, nombre)
            self.assertContains(respuesta, AVISO_VISTA_PREVIA)

    def test_superadmin_solo_ve_lo_visible_tambien_en_vista_previa(self):
        self.activo('beta', self.comida)
        Empresa.objects.filter(slug='beta').update(activa=False)
        respuesta = self.ver('explorar_inicio', usuario=self.superadmin)
        self.assertEqual(self.slugs(respuesta), {'alfa'})
        self.assertEqual(self.ver('explorar_negocio', 'beta', usuario=self.superadmin).status_code, 404)

    def test_abierto_el_publico_ve_todo_sin_aviso(self):
        abrir_directorio()
        for nombre, args in (('explorar_inicio', []), ('explorar_categoria', ['comida']),
                             ('explorar_negocio', ['alfa'])):
            respuesta = self.ver(nombre, *args)
            self.assertEqual(respuesta.status_code, 200, nombre)
            self.assertNotContains(respuesta, AVISO_VISTA_PREVIA)
        self.assertNotContains(self.ver('explorar_inicio', usuario=self.superadmin), AVISO_VISTA_PREVIA)

    def test_cerrarlo_de_nuevo_vuelve_a_dar_404(self):
        abrir_directorio()
        self.assertEqual(self.ver('explorar_inicio').status_code, 200)
        abrir_directorio(False)
        self.assertEqual(self.ver('explorar_inicio').status_code, 404)

    def test_mirar_el_directorio_no_escribe_nada(self):
        antes = (FichaMega.objects.count(), AjustesMega.objects.count(), HorarioAtencion.objects.count())
        self.ver('explorar_inicio', usuario=self.superadmin)
        self.ver('explorar_negocio', 'alfa', usuario=self.superadmin)
        self.assertEqual(antes, (FichaMega.objects.count(), AjustesMega.objects.count(),
                                 HorarioAtencion.objects.count()))


class InicioYBuscadorTests(BaseDirectorio):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.beta, _ = cls.activo('beta', cls.ropa, 'Camisetas y gorras')
        cls.gamma, _ = cls.activo('gamma', None, 'Sin categoría todavía')
        cls.inactivo, _ = crear_negocio('inactivo')          # sin ficha
        cls.apagado, _ = cls.activo('apagado', cls.comida)
        activacion.cambiar(cls.apagado, cls.superadmin, False, 'Prueba')
        abrir_directorio()

    def test_inicio_lista_solo_los_visibles(self):
        self.assertEqual(self.slugs(self.ver('explorar_inicio')), {'alfa', 'beta', 'gamma'})

    def test_inicio_muestra_solo_las_categorias_activas(self):
        html = self.ver('explorar_inicio').content.decode()
        self.assertIn('Comida', html)
        self.assertIn('Ropa', html)
        self.assertNotIn('Antigua', html)
        self.assertIn(reverse('explorar_categoria', args=['comida']), html)

    def test_el_conteo_de_la_categoria_cuenta_solo_visibles(self):
        Empresa.objects.filter(slug='alfa').update(activa=False)
        respuesta = self.ver('explorar_inicio')
        conteos = {c.slug: c.total for c in respuesta.context['categorias']}
        self.assertEqual(conteos, {'comida': 0, 'ropa': 1})

    def test_buscador_por_nombre_descripcion_y_categoria(self):
        self.assertEqual(self.slugs(self.ver('explorar_inicio', q='alf')), {'alfa'})
        self.assertEqual(self.slugs(self.ver('explorar_inicio', q='  GORRAS ')), {'beta'})
        self.assertEqual(self.slugs(self.ver('explorar_inicio', q='ropa')), {'beta'})
        self.assertEqual(self.slugs(self.ver('explorar_inicio', q='no-existe')), set())

    def test_buscador_no_trae_negocios_no_visibles(self):
        self.assertEqual(self.slugs(self.ver('explorar_inicio', q='apagado')), set())
        self.assertEqual(self.slugs(self.ver('explorar_inicio', q='inactivo')), set())

    def test_buscador_sin_resultados_lo_dice_en_espanol(self):
        self.assertContains(self.ver('explorar_inicio', q='zzz'), 'No encontramos negocios')

    def test_buscador_con_caracteres_raros_no_rompe(self):
        for q in ('%', '_', '\\', "'", '<script>', 'ñ' * 300, '\x00'):
            self.assertEqual(self.ver('explorar_inicio', q=q).status_code, 200, repr(q))

    def test_categoria_lista_solo_sus_visibles(self):
        self.assertEqual(self.slugs(self.ver('explorar_categoria', 'comida')), {'alfa'})
        self.assertEqual(self.slugs(self.ver('explorar_categoria', 'ropa')), {'beta'})

    def test_categoria_inactiva_o_inexistente_da_404(self):
        self.assertEqual(self.ver('explorar_categoria', 'antigua').status_code, 404)
        self.assertEqual(self.ver('explorar_categoria', 'no-existe').status_code, 404)

    def test_el_listado_se_pagina(self):
        for i in range(directorio.POR_PAGINA + 2):
            self.activo(f'tienda{i:02d}', self.ropa)
        primera = self.ver('explorar_inicio')
        self.assertEqual(len(self.slugs(primera)), directorio.POR_PAGINA)
        segunda = self.ver('explorar_inicio', pagina=2)
        self.assertEqual(len(self.slugs(segunda) | self.slugs(primera)), 3 + directorio.POR_PAGINA + 2)
        self.assertEqual(self.ver('explorar_inicio', pagina='x').status_code, 200)
        self.assertEqual(self.ver('explorar_inicio', pagina='9999').status_code, 200)

    def test_el_numero_de_consultas_esta_acotado_por_pagina(self):
        for i in range(directorio.POR_PAGINA + 5):
            self.activo(f'tienda{i:02d}', self.ropa)
            AjustesTienda.de(Empresa.objects.get(slug=f'tienda{i:02d}')).confirmar_horario()
        with CaptureQueriesContext(connection) as consultas:
            self.ver('explorar_inicio')
        # Por negocio de la página: una de horario y una de reseñas; el resto es fijo y no crece con el total.
        self.assertLessEqual(len(consultas), 2 * directorio.POR_PAGINA + 15)

    def test_el_buscador_y_los_datos_van_escapados(self):
        respuesta = self.ver('explorar_inicio', q='<script>alert(1)</script>')
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        html = self.ver('explorar_negocio', 'alfa').content.decode()
        self.assertNotIn('<b>fresco</b>', html)
        self.assertIn('&lt;b&gt;fresco&lt;/b&gt;', html)


class FichaPublicaTests(BaseDirectorio):
    def setUp(self):
        abrir_directorio()

    def test_muestra_nombre_descripcion_categoria_y_enlace_a_la_tienda(self):
        respuesta = self.ver('explorar_negocio', 'alfa')
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Alfa')
        self.assertContains(respuesta, 'Comida')
        self.assertContains(respuesta, 'Pan &lt;b&gt;fresco&lt;/b&gt; cada día')
        self.assertContains(respuesta, 'href="/tienda/alfa/"')

    def test_el_enlace_apunta_al_negocio_correcto(self):
        self.activo('beta', self.ropa)
        html = self.ver('explorar_negocio', 'beta').content.decode()
        self.assertIn('href="/tienda/beta/"', html)
        self.assertNotIn('/tienda/alfa/', html)

    def test_negocio_sin_ficha_o_inactivo_da_404_por_url_directa(self):
        crear_negocio('sinficha')
        self.assertEqual(self.ver('explorar_negocio', 'sinficha').status_code, 404)
        self.activo('apagado', self.comida)
        activacion.cambiar(Empresa.objects.get(slug='apagado'), self.superadmin, False, 'Prueba')
        self.assertEqual(self.ver('explorar_negocio', 'apagado').status_code, 404)

    def test_quien_pierde_el_acceso_desaparece_por_url_directa_y_del_listado(self):
        causas = {
            'suspendido': lambda e: Empresa.objects.filter(pk=e.pk).update(activa=False, suspension_manual=True),
            'vencido': lambda e: e.suscripcion.__class__.objects.filter(empresa=e).update(
                fecha_vencimiento=timezone.now() - timedelta(minutes=1)),
            'sinsuscripcion': lambda e: e.suscripcion.delete(),
            'sinmodulo': lambda e: e.suscripcion.plan.modulos.remove(
                e.suscripcion.plan.modulos.get(codigo='tienda')),
        }
        for slug, romper in causas.items():
            empresa, _ = self.activo(slug, self.comida)
            self.assertEqual(self.ver('explorar_negocio', slug).status_code, 200, slug)
            ficha_antes = FichaMega.objects.filter(empresa=empresa).values().get()
            romper(Empresa.objects.get(pk=empresa.pk))
            self.assertEqual(self.ver('explorar_negocio', slug).status_code, 404, slug)
            self.assertNotIn(slug, self.slugs(self.ver('explorar_inicio')), slug)
            self.assertNotIn(slug, self.slugs(self.ver('explorar_categoria', 'comida')), slug)
            # No se escribe nada: la ficha sigue activa tal cual.
            self.assertEqual(FichaMega.objects.filter(empresa=empresa).values().get(), ficha_antes, slug)

    def test_al_renovar_vuelve_solo(self):
        empresa, _ = self.activo('vuelve', self.comida)
        Empresa.objects.filter(pk=empresa.pk).update(activa=False)
        self.assertEqual(self.ver('explorar_negocio', 'vuelve').status_code, 404)
        Empresa.objects.filter(pk=empresa.pk).update(activa=True)
        self.assertEqual(self.ver('explorar_negocio', 'vuelve').status_code, 200)

    def test_una_categoria_inactiva_no_se_muestra_en_la_ficha(self):
        empresa, _ = self.activo('vieja', self.vieja)
        respuesta = self.ver('explorar_negocio', 'vieja')
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Antigua')

    def test_no_muestra_datos_internos_del_negocio(self):
        html = self.ver('explorar_negocio', 'alfa').content.decode()
        for privado in (self.dueno_alfa.username, self.alfa.suscripcion.plan.nombre, 'alfa@', 'Plan '):
            self.assertNotIn(privado, html, privado)


class AbiertoCerradoTests(BaseDirectorio):
    def setUp(self):
        abrir_directorio()

    def estado(self, slug='alfa'):
        return self.ver('explorar_negocio', slug).context['estado_horario']

    def test_abierto_ahora(self):
        poner_horario(self.alfa, True)
        respuesta = self.ver('explorar_negocio', 'alfa')
        self.assertContains(respuesta, 'Abierto ahora')
        self.assertNotContains(respuesta, 'Cerrado ahora')

    def test_cerrado_ahora(self):
        poner_horario(self.alfa, False)
        respuesta = self.ver('explorar_negocio', 'alfa')
        self.assertContains(respuesta, 'Cerrado ahora')
        self.assertNotContains(respuesta, 'Abierto ahora')

    def test_sin_horario_confirmado_dice_horario_no_disponible_y_no_usa_el_de_defecto(self):
        empresa, _ = self.activo('nuevo', self.comida)
        AjustesTienda.objects.filter(empresa=empresa).update(horario_confirmado_en=None)
        # El de defecto (08:00-18:00 todos los días) diría abierto o cerrado según la hora: no debe usarse.
        for estado_esperado in (True, False):
            poner_horario(empresa, estado_esperado)
            AjustesTienda.objects.filter(empresa=empresa).update(horario_confirmado_en=None)
            respuesta = self.ver('explorar_negocio', 'nuevo')
            self.assertContains(respuesta, 'Horario no disponible')
            self.assertNotContains(respuesta, 'Abierto ahora')
            self.assertNotContains(respuesta, 'Cerrado ahora')

    def test_sin_fila_de_ajustes_tambien_es_horario_no_disponible(self):
        empresa, _ = self.activo('sinajustes', self.comida)
        AjustesTienda.objects.filter(empresa=empresa).delete()
        self.assertContains(self.ver('explorar_negocio', 'sinajustes'), 'Horario no disponible')

    def test_el_listado_muestra_cada_estado(self):
        poner_horario(self.alfa, True)
        cerrada, _ = self.activo('cerrada', self.comida)
        poner_horario(cerrada, False)
        sin, _ = self.activo('sinhorario', self.comida)
        AjustesTienda.objects.filter(empresa=sin).update(horario_confirmado_en=None)
        html = self.ver('explorar_inicio').content.decode()
        fila = lambda slug: html.split(f'data-negocio="{slug}"')[1].split('</article>')[0]
        self.assertIn('Abierto ahora', fila('alfa'))
        self.assertIn('Cerrado ahora', fila('cerrada'))
        self.assertIn('Horario no disponible', fila('sinhorario'))

    def test_mirar_no_crea_filas_de_horario(self):
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.alfa).count(), 0)
        self.ver('explorar_negocio', 'alfa')
        self.ver('explorar_inicio')
        self.assertEqual(HorarioAtencion.objects.filter(empresa=self.alfa).count(), 0)

    def test_estado_horario_en_un_momento_dado(self):
        empresa, _ = self.activo('turnos', self.comida)
        HorarioAtencion.objects.create(empresa=empresa, dia_semana=0, abierto=True,
                                       apertura=time(9, 0), cierre=time(17, 0))
        lunes = timezone.make_aware(datetime(2030, 1, 7, 12, 0))   # lunes
        self.assertEqual(directorio.estado_horario(empresa, lunes), directorio.ABIERTO)
        cierre = timezone.make_aware(datetime(2030, 1, 7, 17, 0))
        self.assertEqual(directorio.estado_horario(empresa, cierre), directorio.CERRADO)
        # Sin horario confirmado, nunca se usa el valor por defecto.
        AjustesTienda.objects.filter(empresa=empresa).update(horario_confirmado_en=None)
        self.assertEqual(directorio.estado_horario(Empresa.objects.get(pk=empresa.pk), lunes),
                         directorio.NO_DISPONIBLE)


class ResenasEnElDirectorioTests(BaseDirectorio):
    def setUp(self):
        abrir_directorio()

    def test_promedio_y_cantidad_solo_de_resenas_visibles_de_esa_empresa(self):
        otra, _ = self.activo('otra', self.comida)
        dar_resena(self.alfa, 5)
        dar_resena(self.alfa, 4)
        dar_resena(self.alfa, 1, visible=False)      # oculta: no cuenta
        dar_resena(otra, 1)                          # de otro negocio: no cuenta
        respuesta = self.ver('explorar_negocio', 'alfa')
        self.assertEqual(respuesta.context['resumen'], {'promedio': 4.5, 'cantidad': 2})
        self.assertContains(respuesta, '4.5')  # decimal del proyecto (es-ec), igual que la tienda
        self.assertContains(respuesta, '2 reseñas')
        self.assertEqual(self.ver('explorar_negocio', 'otra').context['resumen'],
                         {'promedio': 1.0, 'cantidad': 1})

    def test_sin_resenas_visibles_lo_dice_sin_promedio(self):
        dar_resena(self.alfa, 2, visible=False)
        respuesta = self.ver('explorar_negocio', 'alfa')
        self.assertContains(respuesta, 'Aún sin reseñas')
        self.assertEqual(respuesta.context['resumen'], {'promedio': None, 'cantidad': 0})

    def test_el_listado_muestra_el_promedio_de_cada_negocio(self):
        dar_resena(self.alfa, 3)
        beta, _ = self.activo('beta', self.ropa)
        html = self.ver('explorar_inicio').content.decode()
        fila = lambda slug: html.split(f'data-negocio="{slug}"')[1].split('</article>')[0]
        self.assertIn('3.0', fila('alfa'))
        self.assertIn('Aún sin reseñas', fila('beta'))

    def test_no_se_muestran_comentarios_ni_nombres_de_clientes(self):
        dar_resena(self.alfa, 5)
        html = self.ver('explorar_negocio', 'alfa').content.decode()
        self.assertNotIn('Cliente 1', html)
        self.assertNotIn('example.com', html)

    def test_el_directorio_no_modifica_las_resenas(self):
        dar_resena(self.alfa, 5)
        antes = list(Resena.objects.order_by('pk').values())
        self.ver('explorar_negocio', 'alfa')
        self.ver('explorar_inicio')
        self.assertEqual(list(Resena.objects.order_by('pk').values()), antes)


class ParidadVisiblesTests(BaseDirectorio):
    def veredictos(self, empresa):
        empresa = Empresa.objects.get(pk=empresa.pk)
        ficha = FichaMega.objects.filter(empresa=empresa).first()
        esperado = bool(ficha and ficha.activo and tienda_abierta(empresa))
        return esperado, directorio.visibles().filter(pk=empresa.pk).exists()

    def comprobar(self, empresa, esperado, mensaje):
        a_mano, por_sql = self.veredictos(empresa)
        self.assertEqual(a_mano, esperado, f'{mensaje}: tienda_abierta')
        self.assertEqual(por_sql, a_mano, f'{mensaje}: visibles() debe coincidir con tienda_abierta()')

    def test_paridad_en_cada_caso(self):
        e, _ = self.activo('ok', self.comida)
        self.comprobar(e, True, 'con acceso')

        e, _ = self.activo('susp', self.comida)
        Empresa.objects.filter(pk=e.pk).update(activa=False, suspension_manual=True)
        self.comprobar(e, False, 'suspendida')

        e, _ = self.activo('venc', self.comida)
        e.suscripcion.__class__.objects.filter(empresa=e).update(
            fecha_vencimiento=timezone.now() - timedelta(seconds=1))
        self.comprobar(e, False, 'vencida')

        e, _ = self.activo('sinsus', self.comida)
        e.suscripcion.delete()
        self.comprobar(e, False, 'sin suscripción')

        e, _ = self.activo('sinmod', self.comida)
        e.suscripcion.plan.modulos.clear()
        self.comprobar(e, False, 'sin módulo')

        e, _ = self.activo('sinplan', self.comida)
        e.suscripcion.__class__.objects.filter(empresa=e).update(plan=None)
        self.comprobar(e, False, 'suscripción sin plan')

        e, _ = self.activo('otromod', self.comida)
        e.suscripcion.plan.modulos.set(e.suscripcion.plan.modulos.exclude(codigo='tienda'))
        self.comprobar(e, False, 'plan con otros módulos')

    def test_el_modulo_se_compara_sin_distinguir_mayusculas(self):
        e, _ = self.activo('mayus', self.comida)
        modulo = e.suscripcion.plan.modulos.get(codigo='tienda')
        modulo.codigo = 'Tienda'
        modulo.save()
        self.comprobar(e, True, 'módulo «Tienda»')

    def test_el_plan_con_varios_modulos_no_duplica_el_negocio(self):
        self.assertEqual(directorio.visibles().filter(slug='alfa').count(), 1)

    def test_ficha_inactiva_o_ausente_no_es_visible(self):
        e, _ = crear_negocio('sinficha')
        self.comprobar(e, False, 'sin ficha')
        e2, _ = self.activo('baja', self.comida)
        activacion.cambiar(e2, self.superadmin, False, 'Prueba')
        self.comprobar(e2, False, 'ficha inactiva')

    def test_visibles_no_escribe_nada(self):
        antes = FichaMega.objects.order_by('pk').values_list('pk', 'activo', 'actualizado_en')
        antes = list(antes)
        list(directorio.visibles())
        self.assertEqual(list(FichaMega.objects.order_by('pk').values_list('pk', 'activo', 'actualizado_en')), antes)


class TextosDelDirectorioTests(BaseDirectorio):
    def test_las_paginas_estan_en_espanol(self):
        abrir_directorio()
        html = self.ver('explorar_inicio').content.decode()
        self.assertIn('<html lang="es"', html)
        for texto in ('Explorar negocios', 'Buscar', 'Categorías'):
            self.assertIn(texto, html)
        ficha = self.ver('explorar_negocio', 'alfa').content.decode()
        self.assertIn('Ir a la tienda', ficha)
        self.assertIn('Volver', ficha)

    def test_el_superadmin_tiene_enlace_a_la_vista_previa_en_la_lista_del_mega(self):
        cliente = Client()
        cliente.force_login(self.superadmin)
        html = cliente.get(reverse('mega_lista')).content.decode()
        self.assertIn('Vista previa del directorio', html)
        self.assertIn('href="/explorar/"', html)
