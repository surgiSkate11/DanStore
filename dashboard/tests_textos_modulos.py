"""Nombres claros en botones, enlaces y títulos de los módulos (odd/tasks/lote-2-diseno.md, T2, S2).

Cada texto cambiado se renderiza por el cliente de pruebas: el texto nuevo tiene que estar
y el viejo no. Las filas corresponden a la sección 5.2 de odd/diagnostico/agente-3-diseno.md.
"""
import re

from django.contrib.auth.models import User
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from usuarios.models import RolEmpresa
from empresas.testing import crear_empresa_con_dueno
from sorteos.models import Premio, Sorteo, SorteoPremio
from sorteos.testing import dar_consentimiento_de_sorteos

MARCA = 'Marca de Prueba'


def titulo_de_pestana(respuesta):
    return re.search(r'<title>(.*?)</title>', respuesta.content.decode(), re.S).group(1).strip()


class MarcaConfiguradaMixin:
    """La marca sale de `app_name` (context processor); se fija en caché para no depender de la base."""

    def fijar_marca(self):
        cache.set('saas_app_name', MARCA, 3600)
        cache.set('saas_support_email', '', 3600)
        self.addCleanup(cache.clear)

    def assertTituloConMarca(self, respuesta, comienzo):
        titulo = titulo_de_pestana(respuesta)
        self.assertTrue(titulo.startswith(comienzo), titulo)
        self.assertTrue(titulo.endswith(MARCA), titulo)
        self.assertNotIn('Tiendita', titulo)

    def assertSinVolverSolo(self, respuesta):
        """Ningún «Volver» suelto: tiene que nombrar su destino."""
        self.assertNotRegex(respuesta.content.decode(), r'</i>\s*Volver\s*<')


class TextosDeSorteosTests(MarcaConfiguradaMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-textos')
        cls.cliente = Cliente.objects.create(nombre='Ana Textos', ruc_cedula='1700000001')
        cls.cliente.empresas.add(cls.empresa)
        # Los sorteos automáticos solo incluyen a clientes con consentimiento (Referidos R3).
        dar_consentimiento_de_sorteos(cls.cliente, cls.empresa)

    def setUp(self):
        self.fijar_marca()
        self.client.force_login(self.dueno)

    def crear_sorteo(self, tipo):
        sorteo = Sorteo.objects.create(
            empresa=self.empresa, nombre=f'Sorteo {tipo}', tipo=tipo, criterio='todos', cantidad_cofres=1,
        )
        premio = Premio.objects.create(empresa=self.empresa, nombre='Pan gratis', tipo='producto_gratis')
        SorteoPremio.objects.create(sorteo=sorteo, premio=premio, numero_cofre=1)
        return sorteo

    def test_lista_usa_nuevo_sorteo_y_jugar_sorteo(self):
        self.crear_sorteo('ruleta')
        respuesta = self.client.get(reverse('lista_sorteos'))
        self.assertContains(respuesta, 'Nuevo sorteo')
        self.assertContains(respuesta, 'Jugar sorteo')
        for viejo in ('Crear Sorteo', 'Iniciar Sorteo'):
            self.assertNotContains(respuesta, viejo)
        self.assertTituloConMarca(respuesta, 'Sorteos')

    def test_lista_vacia_usa_nuevo_sorteo_en_vez_de_crear_primer_sorteo(self):
        respuesta = self.client.get(reverse('lista_sorteos'))
        self.assertContains(respuesta, 'Nuevo sorteo')
        self.assertNotContains(respuesta, 'Crear Primer Sorteo')
        self.assertNotContains(respuesta, 'Crear Sorteo')

    def test_crear_sorteo_titulo_nuevo_sorteo(self):
        respuesta = self.client.get(reverse('crear_sorteo'))
        self.assertTituloConMarca(respuesta, 'Nuevo sorteo')
        self.assertNotIn('Crear Sorteo - ', titulo_de_pestana(respuesta))

    def test_detalle_nombra_sus_destinos(self):
        sorteo = self.crear_sorteo('ruleta')
        respuesta = self.client.get(reverse('detalle_sorteo', args=[sorteo.id]))
        self.assertContains(respuesta, 'Volver a sorteos')
        self.assertContains(respuesta, 'Editar premios')
        self.assertNotRegex(respuesta.content.decode(), r'</i>\s*Gestionar\s*<')
        self.assertSinVolverSolo(respuesta)
        self.assertTituloConMarca(respuesta, sorteo.nombre)

    def test_cada_juego_vuelve_al_sorteo(self):
        for tipo in ('ruleta', 'cofre', 'caja', 'semaforo', 'ranking'):
            with self.subTest(tipo=tipo):
                sorteo = self.crear_sorteo(tipo)
                respuesta = self.client.get(reverse('ejecutar_sorteo', args=[sorteo.id]))
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, 'Volver al sorteo')
                self.assertSinVolverSolo(respuesta)


class TextosDeClientesTests(MarcaConfiguradaMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-clientes')
        cls.ana = Cliente.objects.create(nombre='Ana Real', ruc_cedula='1700000002')
        cls.temporal = Cliente.objects.create(nombre='Importado Uno', ruc_cedula='SYS-0001')
        cls.otro = Cliente.objects.create(nombre='Importado Dos', ruc_cedula='SYS-0002')
        for c in (cls.ana, cls.temporal, cls.otro):
            c.empresas.add(cls.empresa)

    def setUp(self):
        self.fijar_marca()
        self.client.force_login(self.dueno)

    def test_lista_cuenta_clientes_sin_cedula_real_y_ofrece_ver_cliente(self):
        respuesta = self.client.get(reverse('lista_clientes'))
        self.assertContains(respuesta, '2 clientes sin cédula real')
        self.assertContains(respuesta, 'Ver cliente')
        self.assertNotContains(respuesta, 'Requieren Atención')
        self.assertNotContains(respuesta, 'Historial</span>')
        self.assertNotContains(respuesta, 'Ver Historial')
        self.assertTituloConMarca(respuesta, 'Directorio de Clientes')

    def test_un_solo_cliente_sin_cedula_real_va_en_singular(self):
        self.otro.empresas.remove(self.empresa)
        respuesta = self.client.get(reverse('lista_clientes'))
        self.assertContains(respuesta, '1 cliente sin cédula real')
        self.assertNotContains(respuesta, '1 clientes sin cédula real')

    def test_titulos_de_crear_y_detalle_usan_la_marca(self):
        self.assertTituloConMarca(self.client.get(reverse('crear_cliente')), 'Nuevo cliente')
        respuesta = self.client.get(reverse('detalle_cliente', args=[self.ana.id]))
        self.assertTituloConMarca(respuesta, 'Perfil de Ana Real')

    def test_ranking_de_clientes_se_llama_mejores_clientes(self):
        # `clientes/top_clientes.html` no tiene ruta propia: se renderiza la plantilla tal cual.
        html = render_to_string('clientes/top_clientes.html', {'app_name': MARCA, 'clientes': [], 'permisos': {}})
        titulo = re.search(r'<title>(.*?)</title>', html, re.S).group(1).strip()
        self.assertEqual(titulo, f'Mejores clientes - {MARCA}')
        self.assertNotIn('Lista de Clientes', titulo)


class TextosDeProductosYSeguridadTests(MarcaConfiguradaMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-productos')

    def setUp(self):
        self.fijar_marca()

    def test_productos_importar_excel_csv_y_titulos_con_marca(self):
        self.client.force_login(self.dueno)
        lista = self.client.get(reverse('lista_productos'))
        self.assertContains(lista, 'Importar Excel/CSV')
        self.assertNotRegex(lista.content.decode(), r'</i>\s*Importar\s*<')
        self.assertTituloConMarca(lista, 'Productos')
        self.assertTituloConMarca(self.client.get(reverse('importar_excel')), 'Importar Productos')
        self.assertTituloConMarca(self.client.get(reverse('crear_producto')), '')

    def test_busqueda_de_productos_dice_que_campos_busca(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('lista_productos'))
        self.assertContains(respuesta, 'Nombre, marca, color, categoría…')
        self.assertContains(respuesta, 'Busca en nombre, marca, categoría, color, variante, descripción y tipo')
        self.assertNotContains(respuesta, 'placeholder="Nombre, marca, categoría..."')
        self.assertNotIn('sku', respuesta.content.decode().lower())

    def test_login_usa_la_marca_configurada(self):
        respuesta = self.client.get(reverse('login'))
        self.assertTituloConMarca(respuesta, 'Iniciar Sesión')

    def test_recuperar_acceso_vuelve_a_iniciar_sesion(self):
        for nombre in ('password_reset', 'password_reset_done', 'username_reset', 'username_reset_done'):
            with self.subTest(vista=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertContains(respuesta, 'Volver a iniciar sesión')
                self.assertNotContains(respuesta, 'Volver al Login')

    def test_onboarding_pendiente_usa_la_marca(self):
        # Sin empresa asignada el dueño ve `onboarding_pendiente.html`.
        self.dueno.profile.onboarding_completado = False
        self.dueno.profile.empresa = None
        self.dueno.profile.save(update_fields=['onboarding_completado', 'empresa'])
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('onboarding'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertTituloConMarca(respuesta, 'Bienvenida')
        self.assertNotContains(respuesta, '¡Bienvenida a Tiendita!')
        self.assertContains(respuesta, 'Puedes personalizar')
        self.assertNotContains(respuesta, 'Podés')

    def test_modales_del_producto_se_cierran_en_espanol(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('crear_producto'))
        self.assertContains(respuesta, 'aria-label="Cerrar"')
        self.assertNotContains(respuesta, 'aria-label="Close"')


class TextosDeEmpresaYPerfilTests(MarcaConfiguradaMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-empresa')

    def setUp(self):
        self.fijar_marca()
        self.client.force_login(self.dueno)
        # El formulario de empleados solo aparece si la empresa ya tiene un rol.
        RolEmpresa.objects.create(empresa=self.empresa, nombre='Cajero')

    def test_usuario_para_iniciar_sesion_en_perfil_y_empleados(self):
        for nombre in ('perfil', 'lista_empleados'):
            with self.subTest(vista=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertContains(respuesta, 'Usuario para iniciar sesión')
                self.assertNotContains(respuesta, '(Login)')
        self.assertTituloConMarca(self.client.get(reverse('perfil')), 'Mi Perfil')
        perfil = self.client.get(reverse('perfil'))
        self.assertContains(perfil, 'el que usas con tus clientes')
        self.assertNotContains(perfil, 'usás')
        self.assertNotContains(perfil, 'tenés')

    def test_diseno_de_la_tienda_sin_nombres_en_ingles_y_sin_dashboard(self):
        respuesta = self.client.get(reverse('configuracion_tienda'))
        for nuevo in ('>Claro<', '>Oscuro<', '>Cálido<'):
            self.assertContains(respuesta, nuevo)
        # Tienda T1: el umbral de stock (y su ayuda «del Inicio») pasó a Productos → Ajustes de inventario.
        self.assertContains(self.client.get(reverse('ajustes_inventario')), 'del Inicio')
        for viejo in ('Soft Premium', 'Dark Premium', 'Warm Premium', 'del Dashboard'):
            self.assertNotContains(respuesta, viejo)
        for nuevo in ('>Tecnológico<', '>Rosa<', '>Esmeralda<', '>Minimalista<', '>Coral<',
                      'Cada tarjeta muestra el resultado', 'Título de la Tienda (portada)'):
            self.assertContains(respuesta, nuevo)
        for viejo in ('Luxury Tech', 'Rose Elegance', 'Emerald Fresh', 'Minimal Mono', 'Sunset Coral',
                      'se verá: barra de header', '(Hero)'):
            self.assertNotContains(respuesta, viejo)

    def test_cuentas_bancarias_vuelve_al_diseno_de_la_tienda(self):
        respuesta = self.client.get(reverse('cuentas_bancarias'))
        self.assertContains(respuesta, 'Volver al diseño de la tienda')
        self.assertNotContains(respuesta, 'Volver a la tienda<')

    def test_configuracion_inicial_habla_de_inicio(self):
        respuesta = self.client.get(reverse('configuracion_inicial'))
        self.assertContains(respuesta, 'Inicio</a>')
        self.assertNotContains(respuesta, 'Dashboard')
        self.assertNotContains(respuesta, 'Ir al Dashboard')


class TextosDeVentasTests(TestCase):
    """Complementa ventas/tests_textos_claros.py: el tuteo de la lista vacía (la interfaz no usa voseo)."""

    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-ventas-textos')

    def test_lista_vacia_usa_tuteo(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('lista_ventas'))
        self.assertContains(respuesta, 'Registra la primera desde el punto de venta.')
        self.assertNotContains(respuesta, 'Registrá')

    def test_ir_a_ventas_en_deudas_y_configuracion(self):
        self.client.force_login(self.dueno)
        for nombre in ('lista_deudas', 'configuracion_facturas'):
            with self.subTest(vista=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertContains(respuesta, 'Ir a ventas')
                self.assertNotContains(respuesta, 'Volver a Ventas')


class TextosDelPanelSaasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = User.objects.create_superuser('root_textos_mod', 'root@example.com', 'Clave-prueba-123')

    def setUp(self):
        self.client.force_login(self.root)

    def test_empresas_en_vez_de_inquilinos(self):
        respuesta = self.client.get(reverse('saas_empresas'))
        self.assertContains(respuesta, '<title>Empresas |')
        self.assertContains(respuesta, 'No hay empresas registradas')
        for viejo in ('(Tenants)', 'Gestión de Inquilinos', 'No hay inquilinos registrados'):
            self.assertNotContains(respuesta, viejo)

    def test_panel_y_configuracion_usan_el_nombre_del_menu(self):
        panel = self.client.get(reverse('dashboard_saas'))
        self.assertContains(panel, '<title>Panel |')
        self.assertContains(panel, 'Empresas registradas en la plataforma')
        self.assertContains(panel, 'Directorio de empresas')
        for viejo in ('Panel de Control', 'Inquilinos registrados', 'Directorio de Inquilinos', 'Empresa / Inquilino'):
            self.assertNotContains(panel, viejo)
        config = self.client.get(reverse('saas_configuracion'))
        self.assertContains(config, '<title>Configuración |')
        self.assertContains(config, 'cobrar planes automáticamente a tus empresas')
        self.assertNotContains(config, 'Configuración Global |')
        self.assertNotContains(config, 'a tus inquilinos')
        self.assertNotContains(config, 'Ajustes Globales')
        self.assertNotContains(config, '(Settings)')

    def test_soporte_se_llama_igual_que_en_el_menu(self):
        respuesta = self.client.get(reverse('saas_tickets'))
        self.assertContains(respuesta, '<title>Soporte |')
        self.assertNotContains(respuesta, 'Bandeja de Soporte')

    def test_equipo_pide_usuario_para_iniciar_sesion(self):
        respuesta = self.client.get(reverse('saas_equipo'))
        self.assertContains(respuesta, 'Usuario para iniciar sesión')
        self.assertNotContains(respuesta, 'Usuario (Login)')
        self.assertContains(respuesta, '¿Confirmas que quieres')
        for viejo in ('Confirmás', 'querés', 'inquilinos'):
            self.assertNotContains(respuesta, viejo)

    def test_la_lista_generica_vuelve_a_base_de_datos(self):
        respuesta = self.client.get(reverse('saas_listar_registros', args=['empresas', 'plan']))
        self.assertContains(respuesta, 'Volver a Base de datos')
        self.assertNotRegex(respuesta.content.decode(), r'</i>\s*Volver\s*<')

    def test_el_formulario_generico_vuelve_a_la_lista_y_no_al_historial(self):
        respuesta = self.client.get(reverse('saas_crear_registro', args=['empresas', 'plan']))
        self.assertContains(respuesta, 'Volver a la lista')
        self.assertNotContains(respuesta, 'history.back')
