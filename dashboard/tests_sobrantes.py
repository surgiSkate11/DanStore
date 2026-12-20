"""Lo que sobra en el Inicio, Base de datos y la administración (odd/tasks/lote-2-diseno.md, T3, S3)."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from empresas.models import Plan
from empresas.testing import crear_empresa_con_dueno
from sorteos.models import Sorteo
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile


class InicioSinRepetidosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-inicio')
        # Con un plan que incluye ventas, productos, clientes y reportes: es lo que antes
        # llenaba el Inicio de accesos repetidos.
        plan = Plan.objects.create(nombre='Plan completo')
        for codigo in ('ventas', 'productos', 'clientes', 'reportes', 'tienda'):  # con tienda: la guía tiene pasos
            modulo, _ = ModuloSaaS.objects.get_or_create(codigo=codigo, defaults={'nombre': codigo.title()})
            plan.modulos.add(modulo)
        cls.empresa.suscripcion.plan = plan
        cls.empresa.suscripcion.save()

    def inicio(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_no_repite_accesos_del_menu(self):
        respuesta = self.inicio()
        for texto in ('Ver análisis completo', 'Accesos rápidos</h3>', 'Nueva Factura', 'Añadir Producto',
                      'Ver Reportes', 'Exportar Clientes', 'welcome-banner', 'bi-lightbulb'):
            with self.subTest(texto=texto):
                self.assertNotContains(respuesta, texto)

    def test_titulo_inicio_y_un_solo_boton_de_nueva_venta(self):
        respuesta = self.inicio()
        self.assertContains(respuesta, '<title>Inicio')
        self.assertContains(respuesta, '>Inicio</h1>')
        self.assertNotContains(respuesta, '<title>Dashboard')
        self.assertContains(respuesta, 'Nueva venta')
        contenido = respuesta.content.decode().split('id="contenido-principal"', 1)[1].split('</main>', 1)[0]
        self.assertEqual(contenido.count(f'href="{reverse("crear_venta")}"'), 1)

    def test_conserva_utilidad_y_las_secciones_de_datos(self):
        respuesta = self.inicio()
        self.assertContains(respuesta, 'Utilidad estimada del mes')
        self.assertContains(respuesta, 'producto')
        self.assertContains(respuesta, 'Este mes vs. el anterior')
        self.assertContains(respuesta, 'Ventas por estado')
        self.assertContains(respuesta, 'Stock por agotarse')
        self.assertContains(respuesta, 'Así va <strong>Tienda-Inicio</strong> hoy')

    def test_aviso_de_configuracion_sin_flecha(self):
        respuesta = self.inicio()
        self.assertContains(respuesta, 'Completar configuración')
        self.assertNotContains(respuesta, 'Continuar <i class="bi bi-arrow-right"></i>')

    def test_empleado_sin_permiso_de_crear_no_ve_nueva_venta_ni_utilidad(self):
        modulo = ModuloSaaS.objects.get(codigo='ventas')
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Solo consulta', permisos_detallados={'ventas': ['ver']})
        cargo.modulos_permitidos.add(modulo)
        empleado = User.objects.create_user('empleado_inicio', password='Clave-prueba-123')
        UserProfile.objects.update_or_create(user=empleado, defaults={
            'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo, 'onboarding_completado': True})
        self.client.force_login(empleado)
        respuesta = self.client.get(reverse('dashboard_tenant'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '>Inicio</h1>')
        self.assertNotContains(respuesta, 'Nueva venta')
        self.assertNotContains(respuesta, 'Utilidad estimada del mes')
        for texto in ('Ver análisis completo', 'Exportar Clientes', 'Accesos rápidos</h3>'):
            self.assertNotContains(respuesta, texto)


class BaseDeDatosSimpleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = User.objects.create_superuser('root_bd', 'root@example.com', 'Clave-prueba-123')

    def test_sin_emojis_ni_jerga_y_con_textos_claros(self):
        self.client.force_login(self.root)
        respuesta = self.client.get(reverse('saas_control_panel'))
        self.assertEqual(respuesta.status_code, 200)
        for texto in ('📦', '🏢', '👥', 'CRUD', 'Tenant', 'Bruto', 'Profiles', 'Explorar BD',
                      'ADMINISTRADOR GLOBAL', 'bg-indigo', 'btn-info text-white'):
            with self.subTest(texto=texto):
                self.assertNotContains(respuesta, texto)
        self.assertContains(respuesta, 'Ver registros', count=7)
        self.assertContains(respuesta, 'aria-label="Crear ', count=7)
        self.assertContains(respuesta, '>Base de datos</h1>')
        self.assertContains(respuesta, 'Ver y editar registros de cualquier tabla.')
        self.assertContains(respuesta, '<title>Base de datos')
        self.assertNotContains(respuesta, 'db-header')

    def test_conserva_los_enlaces_a_las_tablas(self):
        self.client.force_login(self.root)
        respuesta = self.client.get(reverse('saas_control_panel'))
        self.assertEqual(respuesta.status_code, 200)
        for app, modelo in (('usuarios', 'modulosaas'), ('empresas', 'plan'), ('empresas', 'suscripcionempresa'),
                            ('empresas', 'empresa'), ('usuarios', 'rolempresa'), ('auth', 'user'),
                            ('usuarios', 'userprofile')):
            with self.subTest(modelo=modelo):
                self.assertContains(respuesta, f'href="{reverse("saas_listar_registros", args=[app, modelo])}"')
                self.assertContains(respuesta, f'href="{reverse("saas_crear_registro", args=[app, modelo])}"')


ICONOS_TIPO = {
    'ruleta': 'bi-bullseye', 'cofre': 'bi-gift', 'caja': 'bi-box2', 'semaforo': 'bi-stoplights', 'ranking': 'bi-trophy',
}
EMOJIS_TIPO = ('🎡', '🎁', '😱', '🚦', '🏆', '🎯')


class AdministracionSinEmojisTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-emojis')
        cls.sorteos = {
            tipo: Sorteo.objects.create(empresa=cls.empresa, nombre=f'Sorteo {tipo}', tipo=tipo, criterio='todos')
            for tipo in ICONOS_TIPO
        }

    def setUp(self):
        self.client.force_login(self.dueno)

    def test_lista_y_detalle_usan_icono_de_bootstrap_por_tipo(self):
        # El nombre del tipo («😱 Caja Misteriosa») viene de las opciones del modelo, que este lote
        # no toca; lo que se prueba es el ícono que dibuja cada plantilla.
        lista = self.client.get(reverse('lista_sorteos'))
        self.assertEqual(lista.status_code, 200)
        for tipo, icono in ICONOS_TIPO.items():
            with self.subTest(tipo=tipo, pantalla='lista'):
                self.assertContains(lista, f'<i class="bi {icono}" aria-hidden="true"></i>')
            with self.subTest(tipo=tipo, pantalla='detalle'):
                detalle = self.client.get(reverse('detalle_sorteo', args=[self.sorteos[tipo].id]))
                self.assertEqual(detalle.status_code, 200)
                self.assertContains(detalle, f'<i class="bi {icono}" aria-hidden="true"></i>')
                self.assertContains(detalle, f'Sorteo {tipo}')
                # El tipo escrito («🎡 Ruleta…») viene del modelo; el cuadro del ícono no lleva emoji.
                bloque = detalle.content.decode().split('<div class="icon-sorteo me-4">', 1)[1].split('</div>', 1)[0]
                self.assertNotRegex(bloque, '[\U0001F300-\U0001FAFF]')
            lista_html = lista.content.decode()
            self.assertNotRegex(lista_html.split('<div class="sorteo-icon">')[1].split('</div>', 1)[0], '[\U0001F300-\U0001FAFF]')
        self.assertNotContains(lista, '🎯')

    def test_lista_vacia_usa_iconos_y_conserva_el_mensaje(self):
        Sorteo.objects.all().delete()
        respuesta = self.client.get(reverse('lista_sorteos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'No hay sorteos activos')
        self.assertContains(respuesta, 'No hay sorteos finalizados')
        self.assertContains(respuesta, '<div class="empty-state-icon"><i class="bi bi-bullseye" aria-hidden="true"></i></div>')
        self.assertContains(respuesta, '<div class="empty-state-icon"><i class="bi bi-trophy" aria-hidden="true"></i></div>')
        for emoji in ('🎯', '🏆'):
            self.assertNotContains(respuesta, emoji)

    def test_crear_sorteo_usa_iconos_y_conserva_los_cinco_tipos(self):
        respuesta = self.client.get(reverse('crear_sorteo'))
        self.assertEqual(respuesta.status_code, 200)
        for tipo, icono in ICONOS_TIPO.items():
            with self.subTest(tipo=tipo):
                self.assertContains(respuesta, f'data-tipo="{tipo}"')
                self.assertContains(respuesta, f'<div class="tipo-icon"><i class="bi {icono}" aria-hidden="true"></i></div>')
        for emoji in EMOJIS_TIPO:
            self.assertNotContains(respuesta, emoji)

    def test_premios_sin_emojis_en_las_opciones(self):
        for tipo in ('semaforo', 'cofre', 'caja'):
            with self.subTest(tipo=tipo):
                respuesta = self.client.get(reverse('gestionar_premios', args=[self.sorteos[tipo].id]))
                self.assertEqual(respuesta.status_code, 200)
                for emoji in ('💰', '💵', '🚚', '🎟', '📦', '❤', '🟢', '🟡', '🔴'):
                    self.assertNotContains(respuesta, emoji)
                self.assertContains(respuesta, '<option value="descuento_porcentaje">Descuento Porcentaje</option>')
                self.assertContains(respuesta, '<option value="gracias">Gracias por Participar</option>')
        semaforo = self.client.get(reverse('gestionar_premios', args=[self.sorteos['semaforo'].id]))
        self.assertContains(semaforo, '<option value="verde">Verde</option>', count=2)
        self.assertContains(semaforo, '<option value="amarillo">Amarillo</option>', count=2)
        self.assertContains(semaforo, '<option value="rojo">Rojo</option>', count=2)


class ProductosYOnboardingSinSobrantesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-productos')

    def test_lista_de_productos_sin_el_tip_de_la_camara(self):
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('lista_productos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'tipCamaraContainer')
        self.assertNotContains(respuesta, 'abrirá la cámara directamente')
        # Lo que debe seguir: el botón de la cámara y el texto de subida que cambia el script.
        self.assertContains(respuesta, 'btnContainerCamara')
        self.assertContains(respuesta, 'Subir/Pegar imagen')

    def test_onboarding_usa_icono_y_no_emoji(self):
        UserProfile.objects.filter(user=self.dueno).update(onboarding_completado=False)
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('onboarding'), follow=False)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '<i class="bi bi-check2-circle text-success" aria-hidden="true"></i>')
        self.assertContains(respuesta, '¡Hola, ')
        self.assertContains(respuesta, 'Tienda-Productos')
        self.assertNotContains(respuesta, '🎉')

    def test_onboarding_pendiente_usa_icono_y_conserva_el_boton(self):
        UserProfile.objects.filter(user=self.dueno).update(onboarding_completado=False, empresa=None)
        self.client.force_login(self.dueno)
        respuesta = self.client.get(reverse('onboarding'), follow=False)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/onboarding_pendiente.html')
        self.assertContains(respuesta, '<i class="bi bi-check2-circle text-success" aria-hidden="true"></i>')
        self.assertContains(respuesta, 'Comenzar')
        for emoji in ('🎉', '✨'):
            self.assertNotContains(respuesta, emoji)
