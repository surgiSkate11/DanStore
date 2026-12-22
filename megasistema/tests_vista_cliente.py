"""Mega sistema F3 (S8 de odd/tasks/mega-m1.md): vista del cliente del superadmin. Solo lectura, no crea pedidos.

Todo se prueba por el cliente de pruebas: lo que recibe cada rol y lo que dice la página.
"""
import re

from django.test import Client
from django.urls import reverse

from clientes.cuentas import crear_cuenta
from empresas.models import Empresa
from ventas.models import Venta

from .models import AjustesMega
from .tests import CLAVE
from .tests_directorio import BaseDirectorio, abrir_directorio

AVISO = 'Vista del cliente: solo lectura, no se pueden hacer pedidos'
AVISO_CERRADO = 'El directorio aún está cerrado: el público todavía no lo ve'
PERMISOS_PROHIBIDOS = {'allow-forms', 'allow-scripts', 'allow-same-origin', 'allow-popups',
                       'allow-top-navigation', 'allow-modals'}


def marcos(respuesta):
    """[(src, tokens del sandbox o None)] de cada <iframe> de la página."""
    html = respuesta.content.decode()
    resultado = []
    for etiqueta in re.findall(r'<iframe\b[^>]*>', html):
        src = re.search(r'\ssrc="([^"]*)"', etiqueta)
        sandbox = re.search(r'\ssandbox(?:="([^"]*)")?', etiqueta)
        tokens = None if sandbox is None else set((sandbox.group(1) or '').split())
        resultado.append((src.group(1) if src else None, tokens))
    return resultado


class VistaClienteTests(BaseDirectorio):
    def test_las_rutas_estan_bajo_saas_mega(self):
        self.assertEqual(reverse('mega_vista_cliente'), '/saas/mega/vista-cliente/')
        self.assertEqual(reverse('mega_vista_cliente', args=[self.alfa.pk]),
                         f'/saas/mega/vista-cliente/{self.alfa.pk}/')

    def urls(self):
        return [reverse('mega_vista_cliente'), reverse('mega_vista_cliente', args=[self.alfa.pk])]

    # ---- acceso ----
    def test_anonimo_va_al_login(self):
        for url in self.urls():
            r = Client().get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn('/login', r['Location'])

    def test_dueno_y_empleado_reciben_403(self):
        for usuario in (self.dueno_alfa, self.empleado):
            for url in self.urls():
                self.assertEqual(self.cliente_de(usuario).get(url).status_code, 403, (usuario, url))

    def test_solo_superadmin_entra(self):
        for url in self.urls():
            self.assertEqual(self.cliente_de(self.superadmin).get(url).status_code, 200, url)

    def cliente_de(self, usuario):
        c = Client()
        c.force_login(usuario)
        return c

    def get(self, *args):
        return self.cliente_de(self.superadmin).get(reverse('mega_vista_cliente', args=args))

    # ---- contenido ----
    def test_dice_que_es_solo_lectura_en_ambas_pantallas(self):
        for r in (self.get(), self.get(self.alfa.pk)):
            self.assertContains(r, AVISO)

    def test_sin_negocio_muestra_el_directorio_en_el_servidor_sin_marcos(self):
        r = self.get()
        self.assertEqual(marcos(r), [])
        self.assertEqual(self.slugs(r), {'alfa'})
        self.assertContains(r, 'Comida')
        self.assertContains(r, 'Aún sin reseñas')

    def test_las_tarjetas_enlazan_a_la_vista_del_cliente_y_no_a_explorar(self):
        r = self.get()
        self.assertContains(r, f'href="{reverse("mega_vista_cliente", args=[self.alfa.pk])}"')
        html = r.content.decode()
        contenido = html[html.index('<main'):html.index('</main>')]
        self.assertNotIn('/explorar/', contenido)

    def test_el_directorio_usa_visibles_y_categorias_de_directorio(self):
        from .tests import crear_negocio
        beta, _ = self.activo('beta', self.ropa, 'Camisetas')
        crear_negocio('gamma')  # sin activar: no aparece
        fuera, _ = self.activo('delta', self.comida)
        Empresa.objects.filter(pk=fuera.pk).update(activa=False)
        r = self.get()
        self.assertEqual(self.slugs(r), {'alfa', 'beta'})
        self.assertContains(r, 'Ropa')
        self.assertNotContains(r, 'Antigua')   # categoría inactiva

    def test_filtra_por_categoria_dentro_de_la_vista(self):
        self.activo('beta', self.ropa, 'Camisetas')
        r = self.cliente_de(self.superadmin).get(reverse('mega_vista_cliente'), {'categoria': 'ropa'})
        self.assertEqual(self.slugs(r), {'beta'})
        r = self.cliente_de(self.superadmin).get(reverse('mega_vista_cliente'), {'categoria': 'no-existe'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.slugs(r), {'alfa', 'beta'})

    def test_directorio_vacio_lo_dice(self):
        Empresa.objects.filter(pk=self.alfa.pk).update(activa=False)
        r = self.get()
        self.assertContains(r, 'Todavía no hay negocios activos en el directorio')

    def test_con_negocio_muestra_su_resumen_y_solo_marco_la_tienda(self):
        r = self.get(self.alfa.pk)
        self.assertEqual([src for src, _ in marcos(r)], [reverse('tienda_publica', args=['alfa'])])
        self.assertEqual(reverse('tienda_publica', args=['alfa']), '/tienda/alfa/')
        self.assertEqual(self.slugs(r), {'alfa'})
        self.assertContains(r, 'sin carrito')
        html = r.content.decode()
        self.assertNotIn('/explorar/', html[html.index('<main'):html.index('</main>')])

    def test_todos_los_marcos_van_con_sandbox_sin_permisos(self):
        for r in (self.get(), self.get(self.alfa.pk)):
            for src, tokens in marcos(r):
                self.assertIsNotNone(tokens, f'{src} sin sandbox')
                self.assertEqual(tokens & PERMISOS_PROHIBIDOS, set(), src)
                # sandbox vacío = el más estricto: ni formularios, ni scripts, ni mismo origen
                self.assertEqual(tokens, set(), src)

    def test_los_marcos_son_del_mismo_origen(self):
        marcos_tienda = marcos(self.get(self.alfa.pk))
        self.assertEqual(len(marcos_tienda), 1)
        for src, _ in marcos_tienda:
            self.assertTrue(src.startswith('/') and not src.startswith('//'), src)

    def test_el_contenido_no_incluye_formularios(self):
        # El marco de la plantilla base trae el botón «cerrar sesión»; se revisa solo el contenido de la vista.
        for r in (self.get(), self.get(self.alfa.pk)):
            html = r.content.decode()
            contenido = html[html.index('<main'):html.index('</main>')].lower()
            self.assertNotIn('<form', contenido)
            self.assertNotIn('csrfmiddlewaretoken', contenido)

    def test_directorio_cerrado_avisa_que_el_publico_no_lo_ve(self):
        for r in (self.get(), self.get(self.alfa.pk)):
            self.assertContains(r, AVISO_CERRADO)

    def test_directorio_abierto_no_muestra_el_aviso_de_cerrado(self):
        abrir_directorio()
        for r in (self.get(), self.get(self.alfa.pk)):
            self.assertNotContains(r, AVISO_CERRADO)
            self.assertContains(r, AVISO)

    def test_resumen_publico_del_negocio(self):
        r = self.get(self.alfa.pk)
        self.assertContains(r, 'Comida')
        self.assertContains(r, 'Pan &lt;b&gt;fresco&lt;/b&gt; cada día')
        self.assertNotContains(r, '<b>fresco</b>')

    def test_no_muestra_datos_personales(self):
        crear_cuenta(self.alfa, 'Ana Pérez', '0991234567', 'ana@example.com', CLAVE, cedula='0102030405')
        for r in (self.get(), self.get(self.alfa.pk)):
            html = r.content.decode()
            for dato in ('Ana Pérez', 'ana@example.com', '0991234567', '0102030405', self.dueno_alfa.email):
                if dato:
                    self.assertNotIn(dato, html)

    # ---- negocios que no se pueden mostrar ----
    def test_negocio_inexistente_da_404(self):
        self.assertEqual(self.get(999999).status_code, 404)

    def test_negocio_sin_tienda_abierta_explica_y_no_pone_marco_de_tienda(self):
        Empresa.objects.filter(pk=self.alfa.pk).update(activa=False, suspension_manual=True)
        r = self.get(self.alfa.pk)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'La tienda de este negocio no está abierta para compradores')
        self.assertContains(r, AVISO)
        self.assertEqual(marcos(r), [])

    def test_negocio_fuera_del_directorio_pero_con_tienda_abierta_solo_muestra_la_tienda(self):
        from .tests import crear_negocio
        otro, _ = crear_negocio('gamma')  # nunca activado en el mega
        r = self.get(otro.pk)
        self.assertEqual([src for src, _ in marcos(r)], [reverse('tienda_publica', args=['gamma'])])
        self.assertContains(r, 'no aparece en el directorio')
        self.assertEqual(self.slugs(r), set())

    # ---- no escribe ----
    def test_recorrer_la_vista_no_crea_ventas_ni_cambia_nada(self):
        ventas = Venta.objects.count()
        cambios = list(Empresa.objects.values_list('pk', 'activa'))
        ajustes = AjustesMega.directorio_publico()
        c = self.cliente_de(self.superadmin)
        paginas = [reverse('mega_vista_cliente'), reverse('mega_vista_cliente', args=[self.alfa.pk])]
        for url in list(paginas):
            r = c.get(url)
            paginas += [src for src, _ in marcos(r)]
        for url in paginas:
            self.assertEqual(c.get(url).status_code, 200, url)
        self.assertEqual(Venta.objects.count(), ventas)
        self.assertEqual(list(Empresa.objects.values_list('pk', 'activa')), cambios)
        self.assertEqual(AjustesMega.directorio_publico(), ajustes)

    def test_solo_acepta_get(self):
        c = self.cliente_de(self.superadmin)
        ventas = Venta.objects.count()
        for url in self.urls():
            self.assertEqual(c.post(url, {'x': '1'}).status_code, 405, url)
        self.assertEqual(Venta.objects.count(), ventas)

    # ---- los marcos cargan (X-Frame-Options por lectura de settings: DENY salvo SAMEORIGIN) ----
    def test_explorar_sigue_sin_poder_enmarcarse(self):
        for src in (reverse('explorar_inicio'), reverse('explorar_categoria', args=['comida']),
                    reverse('explorar_negocio', args=['alfa'])):
            r = self.cliente_de(self.superadmin).get(src)
            self.assertEqual(r.status_code, 200, src)
            self.assertEqual(r['X-Frame-Options'], 'DENY', src)
        abrir_directorio()
        self.assertEqual(Client().get(reverse('explorar_inicio'))['X-Frame-Options'], 'DENY')

    def test_la_tienda_publica_permite_el_mismo_origen(self):
        r = self.cliente_de(self.superadmin).get(reverse('tienda_publica', args=['alfa']))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['X-Frame-Options'], 'SAMEORIGIN')

    def test_la_pantalla_de_la_vista_no_se_puede_enmarcar(self):
        r = self.get(self.alfa.pk)
        self.assertEqual(r['X-Frame-Options'], 'DENY')

    def test_la_tienda_se_ve_como_visitante_anonimo_en_el_marco(self):
        self.assertEqual(Client().get(reverse('tienda_publica', args=['alfa'])).status_code, 200)

    # ---- accesos desde la lista y la ficha ----
    def test_la_lista_y_la_ficha_enlazan_a_la_vista_del_cliente(self):
        c = self.cliente_de(self.superadmin)
        lista = c.get(reverse('mega_lista'))
        self.assertContains(lista, reverse('mega_vista_cliente'))
        self.assertContains(lista, reverse('mega_vista_cliente', args=[self.alfa.pk]))
        ficha = c.get(reverse('mega_ficha', args=[self.alfa.pk]))
        self.assertContains(ficha, reverse('mega_vista_cliente', args=[self.alfa.pk]))

    def test_textos_en_espanol(self):
        html = self.get(self.alfa.pk).content.decode()
        for texto in ('Vista del cliente', 'Volver', 'en el directorio', 'Tienda', 'sin carrito'):
            self.assertIn(texto, html)


class HallazgosRevisionNativaTests(BaseDirectorio):
    """Hallazgos informativos de la revisión nativa de F2/F3."""

    def superadmin_logueado(self):
        c = Client()
        c.force_login(self.superadmin)
        return c

    def test_categoria_con_caracter_nul_no_da_500(self):
        c = self.superadmin_logueado()
        self.assertEqual(c.get(reverse('mega_vista_cliente'), {'categoria': 'a\x00b'}).status_code, 200)

    def test_el_aviso_no_promete_que_la_tienda_carga_sin_sesion(self):
        html = self.superadmin_logueado().get(reverse('mega_vista_cliente')).content.decode()
        self.assertNotIn('sin tu sesión', html)
        self.assertIn('sin formularios ni scripts', html)
