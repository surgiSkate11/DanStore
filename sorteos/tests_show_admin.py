"""Pruebas de la administración de sorteos (odd/tasks/sorteos-show.md, T4; S2, S5, S6, S7).

Se renderiza cada pantalla con el cliente de pruebas. Lo nuevo (sin emojis, movimiento reducido,
teclado, modal de confirmación) falla antes del rediseño; lo existente (campos, ids, funciones,
textos, aislamiento por empresa) se conserva.
"""
import re
from pathlib import Path

from django.template.loader import get_template
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from sorteos.models import Participante, Premio, ResultadoSorteo, Sorteo, SorteoPremio

EMOJI = re.compile('[\U0001F000-\U0001FAFF☀-➿⭐⭕️‍]')
PLANTILLAS = [
    'sorteos/lista_sorteos.html',
    'sorteos/crear_sorteo.html',
    'sorteos/detalle_sorteo.html',
    'sorteos/gestionar_premios.html',
    'sorteos/gestionar_participantes.html',
]


def fuente(nombre):
    return Path(get_template(nombre).origin.name).read_text(encoding='utf-8')


def bloque_con_llaves(texto, inicio):
    """Texto entre la llave que abre en `inicio` y su llave de cierre (sin incluirlas)."""
    nivel = 0
    for i in range(inicio, len(texto)):
        if texto[i] == '{':
            nivel += 1
        elif texto[i] == '}':
            nivel -= 1
            if nivel == 0:
                return texto[inicio + 1:i], i
    raise AssertionError('llaves sin cerrar en el CSS')


def css_de(nombre):
    css = '\n'.join(re.findall(r'<style[^>]*>(.*?)</style>', fuente(nombre), re.S))
    return re.sub(r'/\*.*?\*/', '', css, flags=re.S)


def separar_movimiento_reducido(css):
    """(css sin los bloques @media reduce y sin @keyframes, texto de los bloques reduce)."""
    reducido, resto, pos = [], [], 0
    patron = re.compile(r'@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{|@(?:-webkit-)?keyframes\s+[\w-]+\s*\{')
    while True:
        m = patron.search(css, pos)
        if not m:
            resto.append(css[pos:])
            break
        resto.append(css[pos:m.start()])
        cuerpo, fin = bloque_con_llaves(css, m.end() - 1)
        if 'prefers-reduced-motion' in m.group(0):
            reducido.append(cuerpo)
        pos = fin + 1
    return '\n'.join(resto), '\n'.join(reducido)


class AdministracionSorteosBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa, cls.dueno = crear_empresa_con_dueno('tienda-admin-show')
        cls.otra_empresa, cls.otro_dueno = crear_empresa_con_dueno('tienda-ajena-show')
        cls.cliente = Cliente.objects.create(nombre='Ana Administradora', ruc_cedula='1700000101')
        cls.cliente.empresas.add(cls.empresa)
        cls.premio = Premio.objects.create(empresa=cls.empresa, nombre='Pan gratis', tipo='producto_gratis')
        cls.sorteos = {}
        for tipo in ('ruleta', 'cofre', 'caja', 'semaforo', 'ranking'):
            sorteo = Sorteo.objects.create(
                empresa=cls.empresa, nombre=f'Sorteo {tipo}', tipo=tipo, criterio='todos', cantidad_cofres=1,
            )
            SorteoPremio.objects.create(sorteo=sorteo, premio=cls.premio, numero_cofre=1)
            cls.sorteos[tipo] = sorteo
        cls.manual = Sorteo.objects.create(
            empresa=cls.empresa, nombre='Sorteo manual', tipo='ruleta', criterio='manual',
        )
        Participante.objects.create(sorteo=cls.manual, cliente=cls.cliente)
        cls.terminado = Sorteo.objects.create(
            empresa=cls.empresa, nombre='Sorteo terminado', tipo='ruleta', criterio='todos', completado=True,
        )
        ResultadoSorteo.objects.create(sorteo=cls.terminado, cliente=cls.cliente, premio=cls.premio)

    def setUp(self):
        self.client.force_login(self.dueno)

    def pantallas(self):
        return {
            'lista': reverse('lista_sorteos'),
            'crear': reverse('crear_sorteo'),
            'detalle': reverse('detalle_sorteo', args=[self.sorteos['ruleta'].id]),
            'detalle_terminado': reverse('detalle_sorteo', args=[self.terminado.id]),
            'premios': reverse('gestionar_premios', args=[self.sorteos['semaforo'].id]),
            'participantes': reverse('gestionar_participantes', args=[self.manual.id]),
        }

    def html(self, clave):
        respuesta = self.client.get(self.pantallas()[clave])
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()


class PantallasTests(AdministracionSorteosBase):
    def test_cada_pantalla_responde_200(self):
        for clave in self.pantallas():
            with self.subTest(clave):
                self.html(clave)

    def test_las_pantallas_no_dibujan_emojis(self):
        # El contenido principal renderizado (incluye el nombre del tipo, que viene del modelo).
        for clave in self.pantallas():
            with self.subTest(clave):
                principal = re.search(r'<main.*?</main>', self.html(clave), re.S).group(0)
                self.assertEqual(EMOJI.findall(principal), [])

    def test_las_plantillas_no_llevan_emojis_en_el_codigo(self):
        for nombre in PLANTILLAS:
            with self.subTest(nombre):
                self.assertEqual(EMOJI.findall(fuente(nombre)), [])


class MovimientoReducidoTests(AdministracionSorteosBase):
    def test_toda_regla_con_transicion_o_animacion_esta_en_la_regla_de_movimiento_reducido(self):
        for nombre in PLANTILLAS:
            with self.subTest(nombre):
                resto, reducido = separar_movimiento_reducido(css_de(nombre))
                self.assertTrue(reducido, 'falta @media (prefers-reduced-motion: reduce)')
                self.assertRegex(reducido, r'animation:\s*none')
                self.assertRegex(reducido, r'transition:\s*none')
                sin_cubrir = set()
                for selectores, cuerpo in re.findall(r'([^{}]+)\{([^{}]*)\}', resto):
                    if not re.search(r'(?<![\w-])(transition|animation)(-name)?\s*:\s*(?!none)', cuerpo):
                        continue
                    for selector in selectores.split(','):
                        clases = re.findall(r'\.([\w-]+)', selector)
                        if clases and not re.search(r'\.%s(?![\w-])' % re.escape(clases[-1]), reducido):
                            sin_cubrir.add(selector.strip())
                self.assertEqual(sin_cubrir, set())

    def test_no_se_agranda_ni_se_mueve_al_pasar_el_cursor(self):
        # Las tarjetas del sistema de diseño solo cambian borde y sombra.
        for nombre in PLANTILLAS:
            with self.subTest(nombre):
                resto, _ = separar_movimiento_reducido(css_de(nombre))
                for selectores, cuerpo in re.findall(r'([^{}]+)\{([^{}]*)\}', resto):
                    if ':hover' in selectores:
                        self.assertNotRegex(cuerpo, r'transform:\s*(scale|translate)')


class CamposYAccionesExistentesTests(AdministracionSorteosBase):
    def assertTodos(self, html, textos):
        for texto in textos:
            with self.subTest(texto=texto):
                self.assertIn(texto, html)

    def test_lista_conserva_filtros_y_enlaces(self):
        html = self.html('lista')
        self.assertTodos(html, [
            'searchCompletados', 'dateCompletados', 'btnLimpiarFiltrosSorteos', 'data-target="todos"',
            'data-target="activos"', 'data-target="completados"', 'section-activos', 'section-completados',
            'Nuevo sorteo', 'Jugar sorteo', 'Sorteo terminado',
            reverse('crear_sorteo'), reverse('ejecutar_sorteo', args=[self.sorteos['ruleta'].id]),
            reverse('detalle_sorteo', args=[self.sorteos['ruleta'].id]),
        ])

    def test_crear_conserva_campos_y_tipos(self):
        html = self.html('crear')
        self.assertTodos(html, [
            'id="formSorteo"', 'id="inputTipo"', 'name="tipo"', 'name="nombre"', 'name="criterio"',
            'id="selectCriterio"', 'name="descripcion"', 'name="monto_minimo"', 'name="cantidad_minima"',
            'name="top_cantidad"', 'name="cantidad_cofres"', 'divCantidadCofres', 'criteriosEspecificos',
            'csrfmiddlewaretoken', 'data-tipo="ruleta"', 'data-tipo="cofre"', 'data-tipo="caja"',
            'data-tipo="semaforo"', 'data-tipo="ranking"', 'Volver a sorteos',
            '<option value="compras_hoy">', '<option value="manual">',
        ])

    def test_crear_cada_tarjeta_de_tipo_se_alcanza_con_teclado(self):
        html = self.html('crear')
        for tipo in ('ruleta', 'cofre', 'caja', 'semaforo', 'ranking'):
            with self.subTest(tipo=tipo):
                tarjeta = re.search(r'<[^>]*data-tipo="%s"[^>]*>' % tipo, html).group(0)
                self.assertIn('tabindex="0"', tarjeta)
                self.assertIn('role="radio"', tarjeta)
                self.assertIn('aria-checked="false"', tarjeta)

    def test_detalle_conserva_acciones_y_destaca_jugar_sorteo(self):
        html = self.html('detalle')
        self.assertTodos(html, [
            'Volver a sorteos', 'Editar premios', 'ejecutarSorteo', 'participantesList', 'prevPartPage',
            'nextPartPage', 'partPageInfo', 'Criterios del Sorteo', 'Premios Configurados',
            reverse('gestionar_premios', args=[self.sorteos['ruleta'].id]),
            reverse('ejecutar_sorteo', args=[self.sorteos['ruleta'].id]),
        ])
        self.assertIn('Jugar sorteo', html)
        self.assertNotIn('Ejecutar Sorteo', html)

    def test_detalle_terminado_muestra_ganadores_sin_emojis_y_sin_acciones_de_juego(self):
        html = self.html('detalle_terminado')
        self.assertIn('Ana Administradora', html)
        self.assertIn('Pan gratis', html)
        self.assertNotIn('onclick="ejecutarSorteo()"', html)

    def test_detalle_manual_conserva_gestionar_participantes(self):
        respuesta = self.client.get(reverse('detalle_sorteo', args=[self.manual.id]))
        self.assertContains(respuesta, reverse('gestionar_participantes', args=[self.manual.id]))

    def test_premios_conserva_formularios_ids_y_funciones(self):
        html = self.html('premios')
        self.assertTodos(html, [
            'id="formAgregarPremio"', 'id="premioNombre"', 'name="nombre"', 'id="premioTipo"', 'name="tipo"',
            'id="premioValor"', 'name="valor_descuento"', 'id="premioDescripcion"', 'name="descripcion"',
            'id="premioDiasValidez"', 'name="dias_validez"', 'id="premioColor"',
            'name="color"', 'id="premioExistenteId"', 'name="premio_id"', 'id="formUsarExistente"',
            'id="premioExistenteIdForm"', 'id="contadorPremios"', 'id="premiosActuales"',
            'id="modalEliminarPremio"', 'id="seccionExistentes"', 'id="seccionNuevo"',
            'id="seccionConfigurarExistente"', 'id="tabExistentes"', 'id="tabNuevo"',
            'id="nombrePremioSeleccionado"', 'csrfmiddlewaretoken',
            'function mostrarTab', 'function seleccionarPremioExistente', 'function cancelarSeleccion',
            'function agregarPremio', 'function agregarPremioExistente', 'function eliminarPremioDelSorteo',
            'function confirmarEliminarPremio', 'function actualizarCamposPremio', 'function actualizarContador',
            'data-sorteo-premio-id', 'Volver al Sorteo', 'Pan gratis',
            reverse('agregar_premio', args=[self.sorteos['semaforo'].id]),
            reverse('detalle_sorteo', args=[self.sorteos['semaforo'].id]),
        ])

    def test_premios_de_cofre_conserva_numero_de_cofre_y_orden(self):
        respuesta = self.client.get(reverse('gestionar_premios', args=[self.sorteos['cofre'].id]))
        self.assertEqual(respuesta.status_code, 200)
        for texto in ('id="premioNumeroCofre"', 'name="numero_cofre"', 'id="premioOrden"', 'name="orden"'):
            with self.subTest(texto=texto):
                self.assertContains(respuesta, texto)
        self.assertNotContains(respuesta, 'id="premioColor"')

    def test_premios_de_la_biblioteca_se_eligen_con_teclado(self):
        html = self.html('premios')
        tarjeta = re.search(r'<div[^>]*class="[^"]*premio-card[^"]*"[^>]*>', html).group(0)
        self.assertIn('role="button"', tarjeta)
        self.assertIn('tabindex="0"', tarjeta)
        self.assertIn('seleccionarPremioExistente(', tarjeta)

    def test_premios_las_pestanas_comunican_su_estado(self):
        html = self.html('premios')
        for ident in ('tabExistentes', 'tabNuevo'):
            with self.subTest(ident=ident):
                boton = re.search(r'<button[^>]*id="%s"[^>]*>' % ident, html).group(0)
                self.assertIn('aria-selected=', boton)

    def test_participantes_conserva_listas_y_funciones(self):
        html = self.html('participantes')
        self.assertTodos(html, [
            'id="buscarCliente"', 'id="listaParticipantes"', 'id="listaClientes"',
            'function agregarParticipante', 'function eliminarParticipante', 'Ana Administradora',
            'Volver al Sorteo', reverse('detalle_sorteo', args=[self.manual.id]),
        ])

    def test_participantes_agregar_apunta_al_endpoint_real(self):
        self.assertIn(reverse('agregar_participante', args=[self.manual.id]), self.html('participantes'))

    def test_participantes_confirma_con_el_modal_del_sistema_y_no_con_confirm_nativo(self):
        html = self.html('participantes')
        self.assertIn('showConfirmationModal', html)
        self.assertNotRegex(html, r'(?<![\w.])confirm\(')


class AislamientoTests(AdministracionSorteosBase):
    def test_otra_empresa_no_ve_sorteos_ajenos_en_la_lista(self):
        self.client.force_login(self.otro_dueno)
        respuesta = self.client.get(reverse('lista_sorteos'))
        self.assertEqual(respuesta.status_code, 200)
        for sorteo in list(self.sorteos.values()) + [self.manual, self.terminado]:
            with self.subTest(sorteo=sorteo.nombre):
                self.assertNotContains(respuesta, sorteo.nombre)
        self.assertNotContains(respuesta, 'Ana Administradora')

    def test_la_lista_solo_muestra_los_sorteos_propios(self):
        Sorteo.objects.create(empresa=self.otra_empresa, nombre='Secreto de la otra tienda', tipo='ruleta', criterio='todos')
        respuesta = self.client.get(reverse('lista_sorteos'))
        self.assertContains(respuesta, 'Sorteo ruleta')
        self.assertNotContains(respuesta, 'Secreto de la otra tienda')

    def test_las_demas_pantallas_dan_404_para_sorteos_de_otra_empresa(self):
        self.client.force_login(self.otro_dueno)
        for nombre in ('detalle_sorteo', 'gestionar_premios', 'gestionar_participantes'):
            with self.subTest(nombre):
                respuesta = self.client.get(reverse(nombre, args=[self.manual.id]))
                self.assertEqual(respuesta.status_code, 404)
