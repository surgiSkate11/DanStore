"""Mega sistema F9 (S13 de odd/tasks/mega-m1.md): insignias verificables, filtro «abierto ahora» y rendimiento.

Todo se prueba por el cliente de pruebas (lo que recibe el comprador) y por las funciones públicas de
`directorio` e `insignias`. Cada insignia se prueba con dos negocios, para comprobar que el dato de uno
no se le atribuye al otro.
"""
import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from empresas.models import AjustesTienda, Empresa, HorarioAtencion
from productos.models import Producto
from referidos.models import NivelReferido, ProgramaReferidos

from . import directorio, insignias
from .tests import crear_negocio
from .tests_directorio import BaseDirectorio, abrir_directorio, dar_resena, poner_horario

PRECIO = 'precio_local'
STOCK = 'stock_real'
RESENAS = 'resenas_verificadas'
RETIRO = 'retiro_sin_costo'
PREMIOS = 'premios'
TODAS = {PRECIO, STOCK, RESENAS, RETIRO, PREMIOS}


def dar_premios(empresa, estado='activo', con_nivel=True, nivel_activo=True):
    programa = ProgramaReferidos.objects.update_or_create(empresa=empresa, defaults={'estado': estado})[0]
    if con_nivel:
        NivelReferido.objects.update_or_create(
            programa=programa, orden=1, defaults={
                'nombre': 'Primer premio', 'evento': 'primera_compra', 'cantidad': 1,
                'tipo_premio': 'descuento_fijo', 'valor': Decimal('1'), 'activo': nivel_activo})
    return programa


class BaseInsignias(BaseDirectorio):
    def setUp(self):
        abrir_directorio()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.beta, _ = cls.activo('beta', cls.ropa, 'Camisetas')

    def codigos(self, respuesta, slug):
        """Códigos de las insignias que muestra la tarjeta (o la ficha) de `slug`."""
        html = respuesta.content.decode()
        fragmento = html.split(f'data-negocio="{slug}"')[1].split('</article>')[0].split('</section>')[0]
        return set(re.findall(r'data-insignia="([a-z_]+)"', fragmento))

    def en_lista(self, slug, **params):
        return self.codigos(self.ver('explorar_inicio', **params), slug)

    def quitar_ajustes(self, empresa):
        AjustesTienda.objects.filter(empresa=empresa).delete()


class PrecioDelLocalTests(BaseInsignias):
    def test_siempre_aparece_en_cada_negocio_del_listado(self):
        self.assertIn(PRECIO, self.en_lista('alfa'))
        self.assertIn(PRECIO, self.en_lista('beta'))

    def test_aparece_aunque_no_haya_ningun_otro_dato(self):
        self.quitar_ajustes(self.beta)
        Producto.objects.filter(empresa=self.beta).update(stock=0, estado='vendido')
        self.assertEqual(self.en_lista('beta'), {PRECIO})

    def test_aparece_en_la_ficha_del_negocio_y_en_la_categoria(self):
        self.assertIn(PRECIO, self.codigos(self.ver('explorar_negocio', 'alfa'), 'alfa'))
        self.assertIn(PRECIO, self.codigos(self.ver('explorar_categoria', 'comida'), 'alfa'))

    def test_dice_precio_del_local_sin_recargo(self):
        self.assertContains(self.ver('explorar_inicio'), 'Precio del local, sin recargo')


class StockRealTests(BaseInsignias):
    def test_aparece_solo_en_el_negocio_con_existencias(self):
        Producto.objects.filter(empresa=self.beta).update(stock=0, estado='vendido')
        self.assertIn(STOCK, self.en_lista('alfa'))
        self.assertNotIn(STOCK, self.en_lista('beta'))

    def test_desaparece_cuando_se_agota_y_vuelve_al_reponer(self):
        Producto.objects.filter(empresa=self.alfa).update(stock=0, estado='vendido')
        self.assertNotIn(STOCK, self.en_lista('alfa'))
        self.assertIn(STOCK, self.en_lista('beta'))
        Producto.objects.filter(empresa=self.alfa).update(stock=3, estado='disponible')
        self.assertIn(STOCK, self.en_lista('alfa'))

    def test_un_producto_reservado_o_sin_precio_no_cuenta(self):
        """Solo cuenta lo que la tienda deja pedir: disponible, con existencias y con precio (ventas/pedidos.py)."""
        Producto.objects.filter(empresa=self.alfa).update(estado='reservado')
        self.assertNotIn(STOCK, self.en_lista('alfa'))
        Producto.objects.filter(empresa=self.alfa).update(estado='disponible', precio=Decimal('0'))
        self.assertNotIn(STOCK, self.en_lista('alfa'))

    def test_el_producto_de_otro_negocio_no_cuenta(self):
        Producto.objects.filter(empresa=self.alfa).update(stock=0, estado='vendido')
        self.assertNotIn(STOCK, self.en_lista('alfa'))   # beta sí tiene existencias, alfa no las hereda

    def test_se_ve_tambien_en_la_ficha(self):
        self.assertIn(STOCK, self.codigos(self.ver('explorar_negocio', 'alfa'), 'alfa'))


class ResenasVerificadasTests(BaseInsignias):
    def test_aparece_solo_con_una_resena_visible_del_negocio(self):
        dar_resena(self.alfa, 5)
        self.assertIn(RESENAS, self.en_lista('alfa'))
        self.assertNotIn(RESENAS, self.en_lista('beta'))

    def test_una_resena_oculta_no_cuenta_y_al_mostrarla_vuelve(self):
        resena = dar_resena(self.alfa, 4)
        resena.visible = False
        resena.save()
        self.assertNotIn(RESENAS, self.en_lista('alfa'))
        resena.visible = True
        resena.save()
        self.assertIn(RESENAS, self.en_lista('alfa'))

    def test_sin_resenas_no_aparece(self):
        self.assertNotIn(RESENAS, self.en_lista('alfa'))
        self.assertNotIn(RESENAS, self.en_lista('beta'))

    def test_la_resena_de_beta_no_se_atribuye_a_alfa(self):
        dar_resena(self.beta, 3)
        self.assertIn(RESENAS, self.en_lista('beta'))
        self.assertNotIn(RESENAS, self.en_lista('alfa'))

    def test_se_ve_tambien_en_la_ficha(self):
        dar_resena(self.alfa, 5)
        self.assertIn(RESENAS, self.codigos(self.ver('explorar_negocio', 'alfa'), 'alfa'))


class RetiroSinCostoTests(BaseInsignias):
    def test_aparece_solo_si_el_negocio_tiene_retiro_activo(self):
        AjustesTienda.objects.filter(empresa=self.beta).update(retiro_activo=False)
        self.assertIn(RETIRO, self.en_lista('alfa'))
        self.assertNotIn(RETIRO, self.en_lista('beta'))

    def test_desaparece_al_desactivar_el_retiro_y_vuelve_al_activarlo(self):
        AjustesTienda.objects.filter(empresa=self.alfa).update(retiro_activo=False)
        self.assertNotIn(RETIRO, self.en_lista('alfa'))
        self.assertIn(RETIRO, self.en_lista('beta'))
        AjustesTienda.objects.filter(empresa=self.alfa).update(retiro_activo=True)
        self.assertIn(RETIRO, self.en_lista('alfa'))

    def test_sin_fila_de_ajustes_no_se_afirma(self):
        self.quitar_ajustes(self.beta)
        self.assertNotIn(RETIRO, self.en_lista('beta'))
        self.assertIn(RETIRO, self.en_lista('alfa'))

    def test_el_retiro_no_suma_envio_en_el_pedido(self):
        """La insignia promete «sin costo»: lo respalda que el retiro fija envío 0 en la validación del pedido."""
        from ventas.views_pedidos import _validar_entrega
        datos = {'tipo_entrega': 'retiro'}
        self.assertEqual(_validar_entrega(self.alfa, AjustesTienda.de(self.alfa), datos, ''), {})
        self.assertEqual((datos['envio'], datos['zona_envio']), (Decimal('0'), None))


class PremiosDelNegocioTests(BaseInsignias):
    def test_aparece_solo_con_programa_activo(self):
        dar_premios(self.alfa)
        dar_premios(self.beta, estado='pausado')
        self.assertIn(PREMIOS, self.en_lista('alfa'))
        self.assertNotIn(PREMIOS, self.en_lista('beta'))

    def test_pausado_o_terminado_no_aparece_y_al_reactivar_vuelve(self):
        programa = dar_premios(self.alfa)
        for estado in ('pausado', 'terminado'):
            ProgramaReferidos.objects.filter(pk=programa.pk).update(estado=estado)
            self.assertNotIn(PREMIOS, self.en_lista('alfa'), estado)
        ProgramaReferidos.objects.filter(pk=programa.pk).update(estado='activo')
        self.assertIn(PREMIOS, self.en_lista('alfa'))

    def test_sin_programa_no_aparece(self):
        self.assertNotIn(PREMIOS, self.en_lista('alfa'))

    def test_un_programa_activo_sin_premios_activos_no_se_anuncia(self):
        dar_premios(self.alfa, con_nivel=False)
        self.assertNotIn(PREMIOS, self.en_lista('alfa'))
        dar_premios(self.beta, nivel_activo=False)
        self.assertNotIn(PREMIOS, self.en_lista('beta'))

    def test_si_el_plan_no_incluye_referidos_no_aparece(self):
        dar_premios(self.alfa)
        dar_premios(self.beta)
        self.beta.suscripcion.plan.modulos.set(self.beta.suscripcion.plan.modulos.exclude(codigo='referidos'))
        self.assertIn(PREMIOS, self.en_lista('alfa'))
        self.assertNotIn(PREMIOS, self.en_lista('beta'))

    def test_coincide_con_referidos_servicio_programa_activo(self):
        from referidos import servicio
        for empresa in (self.alfa, self.beta):
            for estado in ('activo', 'pausado', 'terminado'):
                dar_premios(empresa, estado=estado)
                empresa = Empresa.objects.get(pk=empresa.pk)
                esperado = servicio.programa_activo(empresa) is not None
                self.assertEqual(PREMIOS in self.en_lista(empresa.slug), esperado, (empresa.slug, estado))

    def test_se_ve_tambien_en_la_ficha(self):
        dar_premios(self.alfa)
        self.assertIn(PREMIOS, self.codigos(self.ver('explorar_negocio', 'alfa'), 'alfa'))


class TextosDeLasInsigniasTests(BaseInsignias):
    def test_todas_juntas_tienen_texto_y_ayuda_en_espanol(self):
        dar_resena(self.alfa, 5)
        dar_premios(self.alfa)
        respuesta = self.ver('explorar_inicio')
        self.assertEqual(self.codigos(respuesta, 'alfa'), TODAS)
        for texto in ('Precio del local, sin recargo', 'Stock real', 'Reseñas verificadas', 'Retiro sin costo',
                      'Premios del negocio'):
            self.assertContains(respuesta, texto)

    def test_cada_insignia_trae_una_ayuda_corta(self):
        dar_resena(self.alfa, 5)
        dar_premios(self.alfa)
        html = self.ver('explorar_inicio').content.decode()
        fila = html.split('data-negocio="alfa"')[1].split('</article>')[0]
        etiquetas = re.findall(r'<li[^>]*data-insignia="([a-z_]+)"[^>]*title="([^"]+)"', fila)
        self.assertEqual({codigo for codigo, _ in etiquetas}, TODAS)
        for codigo, ayuda in etiquetas:
            self.assertGreater(len(ayuda), 20, codigo)
            self.assertLessEqual(len(ayuda), 200, codigo)
        # Además del title (que el móvil no muestra), la ayuda va en texto para lectores de pantalla.
        self.assertEqual(fila.count('class="visually-hidden"'), len(etiquetas))

    def test_la_ficha_muestra_la_explicacion_de_cada_insignia(self):
        respuesta = self.ver('explorar_negocio', 'alfa')
        self.assertContains(respuesta, 'Qué significa')
        self.assertContains(respuesta, 'sin recargo')

    def test_sin_datos_personales_en_las_insignias(self):
        resena = dar_resena(self.alfa, 5)
        html = self.ver('explorar_inicio').content.decode()
        self.assertNotIn(resena.cuenta.email, html)
        self.assertNotIn(resena.cuenta.nombre, html)
        self.assertNotIn(resena.cuenta.telefono, html)

    def test_no_hay_favoritos(self):
        html = self.ver('explorar_inicio').content.decode().lower()
        self.assertNotIn('favorit', html)


class FuncionInsigniasTests(BaseInsignias):
    def test_de_devuelve_el_precio_primero_y_solo_lo_respaldado_por_datos(self):
        dar_resena(self.alfa, 5)
        empresa = insignias.anotar(Empresa.objects.filter(pk=self.alfa.pk)).get()
        self.assertEqual([i.codigo for i in insignias.de(empresa)], [PRECIO, STOCK, RESENAS, RETIRO])

    def test_anotar_no_hace_una_consulta_por_negocio(self):
        for i in range(8):
            self.activo(f'extra{i}', self.ropa)
        with CaptureQueriesContext(connection) as consultas:
            lista = list(insignias.anotar(Empresa.objects.all()))
            for empresa in lista:
                insignias.de(empresa)
        self.assertEqual(len(consultas), 1)


class FiltroAbiertoTests(BaseInsignias):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.cerrada, _ = cls.activo('cerrada', cls.comida, 'Cierra hoy')
        cls.sin, _ = cls.activo('sinhorario', cls.comida, 'Sin horario')
        AjustesTienda.objects.filter(empresa=cls.sin).update(horario_confirmado_en=None)

    def setUp(self):
        super().setUp()
        poner_horario(self.alfa, True)
        poner_horario(self.beta, False)
        poner_horario(self.cerrada, False)
        poner_horario(self.sin, True)    # tiene filas, pero nunca confirmó: el de defecto no es un dato del negocio

    def test_sin_el_filtro_se_ven_todos(self):
        self.assertEqual(self.slugs(self.ver('explorar_inicio')), {'alfa', 'beta', 'cerrada', 'sinhorario'})

    def test_con_el_filtro_solo_los_abiertos_ahora(self):
        self.assertEqual(self.slugs(self.ver('explorar_inicio', abierto='1')), {'alfa'})

    def test_cerrado_y_sin_horario_confirmado_quedan_fuera(self):
        slugs = self.slugs(self.ver('explorar_inicio', abierto='1'))
        self.assertNotIn('cerrada', slugs)
        self.assertNotIn('sinhorario', slugs)

    def test_combina_con_el_buscador(self):
        poner_horario(self.beta, True)
        self.assertEqual(self.slugs(self.ver('explorar_inicio', abierto='1')), {'alfa', 'beta'})
        self.assertEqual(self.slugs(self.ver('explorar_inicio', abierto='1', q='camis')), {'beta'})
        self.assertEqual(self.slugs(self.ver('explorar_inicio', abierto='1', q='cierra hoy')), set())

    def test_combina_con_la_categoria(self):
        poner_horario(self.beta, True)
        self.assertEqual(self.slugs(self.ver('explorar_categoria', 'comida', abierto='1')), {'alfa'})
        self.assertEqual(self.slugs(self.ver('explorar_categoria', 'ropa', abierto='1')), {'beta'})
        poner_horario(self.alfa, False)
        self.assertEqual(self.slugs(self.ver('explorar_categoria', 'comida', abierto='1')), set())

    def test_combina_con_buscador_y_categoria_a_la_vez(self):
        self.assertEqual(self.slugs(self.ver('explorar_categoria', 'comida', abierto='1', q='alf')), {'alfa'})
        self.assertEqual(self.slugs(self.ver('explorar_categoria', 'comida', abierto='1', q='beta')), set())

    def test_solo_el_valor_1_activa_el_filtro(self):
        for valor in ('', '0', 'no', 'x' * 400, '\x00'):
            respuesta = self.ver('explorar_inicio', abierto=valor)
            self.assertEqual(respuesta.status_code, 200, repr(valor))
            self.assertEqual(len(self.slugs(respuesta)), 4, repr(valor))

    def test_sin_resultados_lo_dice_en_espanol(self):
        poner_horario(self.alfa, False)
        respuesta = self.ver('explorar_inicio', abierto='1')
        self.assertContains(respuesta, 'No encontramos negocios abiertos ahora')

    def test_la_casilla_aparece_marcada_con_el_filtro_y_sin_marcar_sin_el(self):
        self.assertRegex(self.ver('explorar_inicio', abierto='1').content.decode(),
                         r'<input[^>]*name="abierto"[^>]*value="1"[^>]*checked')
        sin = self.ver('explorar_inicio').content.decode()
        self.assertRegex(sin, r'<input[^>]*name="abierto"[^>]*value="1"')
        self.assertNotRegex(sin, r'<input[^>]*name="abierto"[^>]*checked')
        self.assertContains(self.ver('explorar_inicio'), 'Abierto ahora')

    def test_la_casilla_tambien_esta_en_la_categoria(self):
        self.assertRegex(self.ver('explorar_categoria', 'comida').content.decode(),
                         r'<input[^>]*name="abierto"[^>]*value="1"')

    def test_las_categorias_del_inicio_conservan_buscador_y_filtro(self):
        html = self.ver('explorar_inicio', abierto='1', q='alf').content.decode()
        enlace = re.search(r'href="(/explorar/c/comida/[^"]*)"', html).group(1)
        consulta = parse_qs(urlparse(enlace.replace('&amp;', '&')).query)
        self.assertEqual(consulta, {'abierto': ['1'], 'q': ['alf']})

    def test_con_el_directorio_cerrado_el_publico_sigue_viendo_404(self):
        abrir_directorio(False)
        self.assertEqual(self.ver('explorar_inicio', abierto='1').status_code, 404)
        self.assertEqual(self.ver('explorar_categoria', 'comida', abierto='1').status_code, 404)

    def test_filtrar_no_escribe_filas_de_horario(self):
        antes = HorarioAtencion.objects.count()
        self.ver('explorar_inicio', abierto='1')
        self.assertEqual(HorarioAtencion.objects.count(), antes)

    def test_el_filtro_funciona_para_el_superadmin_en_vista_previa(self):
        abrir_directorio(False)
        respuesta = self.ver('explorar_inicio', usuario=self.superadmin, abierto='1')
        self.assertEqual(self.slugs(respuesta), {'alfa'})


class PaginacionConservaFiltrosTests(BaseInsignias):
    def test_los_enlaces_de_pagina_conservan_buscador_y_filtro(self):
        for i in range(directorio.POR_PAGINA + 3):
            empresa, _ = self.activo(f'tienda{i:02d}', self.ropa, 'Tienda de barrio')
            poner_horario(empresa, True)
        poner_horario(self.beta, True)
        primera = self.ver('explorar_inicio', abierto='1', q='barrio')
        self.assertEqual(len(self.slugs(primera)), directorio.POR_PAGINA)
        enlace = re.search(r'href="(\?[^"]*pagina=2)"', primera.content.decode()).group(1)
        consulta = parse_qs(enlace.replace('&amp;', '&').lstrip('?'))
        self.assertEqual(consulta, {'abierto': ['1'], 'q': ['barrio'], 'pagina': ['2']})
        segunda = self.client.get(reverse('explorar_inicio') + enlace.replace('&amp;', '&'))
        self.assertEqual(len(self.slugs(segunda)), 3)
        self.assertEqual(self.slugs(segunda) & self.slugs(primera), set())
        # Y el «Anterior» de la segunda página vuelve con los mismos filtros.
        anterior = re.search(r'href="(\?[^"]*)">Anterior', segunda.content.decode()).group(1)
        self.assertEqual(parse_qs(anterior.replace('&amp;', '&').lstrip('?')),
                         {'abierto': ['1'], 'q': ['barrio'], 'pagina': ['1']})

    def test_sin_filtros_el_enlace_solo_lleva_la_pagina(self):
        for i in range(directorio.POR_PAGINA + 1):
            self.activo(f'tienda{i:02d}', self.ropa)
        html = self.ver('explorar_inicio').content.decode()
        self.assertIn('href="?pagina=2"', html)

    def test_la_paginacion_de_la_categoria_conserva_el_filtro(self):
        for i in range(directorio.POR_PAGINA + 1):
            empresa, _ = self.activo(f'tienda{i:02d}', self.ropa)
            poner_horario(empresa, True)
        html = self.ver('explorar_categoria', 'ropa', abierto='1').content.decode()
        self.assertRegex(html, r'href="\?abierto=1&amp;pagina=2"')

    def test_el_texto_con_caracteres_especiales_se_codifica_en_el_enlace(self):
        for i in range(directorio.POR_PAGINA + 1):
            self.activo(f'tienda{i:02d}', self.ropa, 'Pan & café <b>')
        html = self.ver('explorar_inicio', q='Pan & café').content.decode()
        enlace = re.search(r'href="(\?[^"]*pagina=2)"', html).group(1)
        self.assertEqual(parse_qs(enlace.replace('&amp;', '&').lstrip('?'))['q'], ['Pan & café'])


class ParidadAbiertoAhoraTests(BaseInsignias):
    """El filtro SQL «abierto ahora» debe dar el mismo veredicto que `HorarioAtencion.esta_abierto` / `estado_horario`."""
    ZONA = ZoneInfo('America/Guayaquil')

    def veredictos(self, empresa, momento):
        empresa = Empresa.objects.get(pk=empresa.pk)
        en_filtro = directorio.buscar(abierto_ahora=True, ahora=momento).filter(pk=empresa.pk).exists()
        return directorio.estado_horario(empresa, momento) == directorio.ABIERTO, en_filtro

    def momentos(self):
        lunes = datetime(2026, 12, 21, tzinfo=self.ZONA)     # lunes
        for dia in range(7):
            for hora, minuto, seg in ((0, 0, 0), (7, 59, 59), (8, 0, 0), (12, 30, 0), (17, 59, 59), (18, 0, 0),
                                      (23, 59, 59)):
                yield (lunes + timedelta(days=dia)).replace(hour=hora, minute=minuto, second=seg)

    def comprobar(self, empresa, mensaje):
        for momento in self.momentos():
            esperado, obtenido = self.veredictos(empresa, momento)
            self.assertEqual(obtenido, esperado, f'{mensaje} en {momento:%A %H:%M:%S}')

    def test_horario_de_oficina_con_dias_cerrados(self):
        empresa, _ = self.activo('oficina', self.comida)
        for dia in range(7):
            HorarioAtencion.objects.update_or_create(empresa=empresa, dia_semana=dia, defaults={
                'abierto': dia not in (5, 6), 'apertura': time(8, 0) if dia < 5 else None,
                'cierre': time(18, 0) if dia < 5 else None})
        self.comprobar(empresa, 'oficina')

    def test_horario_partido_por_dia(self):
        empresa, _ = self.activo('partido', self.comida)
        for dia in range(7):
            HorarioAtencion.objects.update_or_create(empresa=empresa, dia_semana=dia, defaults={
                'abierto': True, 'apertura': time(7 + dia, 15), 'cierre': time(12 + dia, 45)})
        self.comprobar(empresa, 'partido')

    def test_con_filas_faltantes_se_usa_el_horario_inicial_como_el_modelo(self):
        empresa, _ = self.activo('faltan', self.comida)
        for dia in (0, 2, 4):
            HorarioAtencion.objects.update_or_create(empresa=empresa, dia_semana=dia, defaults={
                'abierto': True, 'apertura': time(10, 0), 'cierre': time(14, 0)})
        self.comprobar(empresa, 'filas faltantes')

    def test_sin_ninguna_fila_pero_confirmado(self):
        empresa, _ = self.activo('vacio', self.comida)
        self.assertEqual(HorarioAtencion.objects.filter(empresa=empresa).count(), 0)
        self.comprobar(empresa, 'sin filas')

    def test_sin_horario_confirmado_nunca_pasa_el_filtro(self):
        empresa, _ = self.activo('noconf', self.comida)
        poner_horario(empresa, True)
        AjustesTienda.objects.filter(empresa=empresa).update(horario_confirmado_en=None)
        for momento in self.momentos():
            self.assertEqual(self.veredictos(empresa, momento), (False, False))

    def test_cambio_de_dia_a_la_hora_local(self):
        """A las 23:30 en Guayaquil ya es el día siguiente en UTC: manda la hora local, no la UTC."""
        empresa, _ = self.activo('noche', self.comida)
        for dia in range(7):
            HorarioAtencion.objects.update_or_create(empresa=empresa, dia_semana=dia, defaults={
                'abierto': dia == 0, 'apertura': time(22, 0) if dia == 0 else None,
                'cierre': time(23, 59) if dia == 0 else None})
        lunes_noche = datetime(2026, 12, 21, 23, 30, tzinfo=self.ZONA)   # lunes local, martes en UTC
        self.assertEqual(self.veredictos(empresa, lunes_noche), (True, True))
        martes_noche = datetime(2026, 12, 22, 23, 30, tzinfo=self.ZONA)
        self.assertEqual(self.veredictos(empresa, martes_noche), (False, False))

    def test_la_tarjeta_y_el_filtro_usan_el_mismo_veredicto(self):
        poner_horario(self.alfa, True)
        poner_horario(self.beta, False)
        html = self.ver('explorar_inicio').content.decode()
        fila = lambda slug: html.split(f'data-negocio="{slug}"')[1].split('</article>')[0]
        self.assertIn('Abierto ahora', fila('alfa'))
        self.assertIn('Cerrado ahora', fila('beta'))


class ResumenAnotadoTests(BaseInsignias):
    def test_el_resumen_de_la_tarjeta_coincide_con_resenas_servicio(self):
        from resenas import servicio
        for estrellas, visible in ((5, True), (2, True), (1, False)):
            dar_resena(self.alfa, estrellas, visible=visible)
        dar_resena(self.beta, 4)
        for empresa in (self.alfa, self.beta):
            tarjeta = {t['empresa'].slug: t for t in self.ver('explorar_inicio').context['tarjetas']}[empresa.slug]
            self.assertEqual(tarjeta['resumen'], servicio.resumen(empresa))
        self.assertEqual(servicio.resumen(self.alfa), {'promedio': 3.5, 'cantidad': 2})

    def test_sin_resenas_visibles_el_resumen_queda_vacio(self):
        dar_resena(self.alfa, 5, visible=False)
        tarjetas = {t['empresa'].slug: t for t in self.ver('explorar_inicio').context['tarjetas']}
        self.assertEqual(tarjetas['alfa']['resumen'], {'promedio': None, 'cantidad': 0})


class RendimientoTests(BaseInsignias):
    def poblar(self, cantidad):
        for i in range(cantidad):
            empresa, _ = self.activo(f'masa{i:02d}', self.ropa, 'Negocio de prueba')
            poner_horario(empresa, i % 2 == 0)
            if i % 3 == 0:
                dar_resena(empresa, 5)
            if i % 2 == 0:
                dar_premios(empresa)

    def consultas(self, nombre, *args, **params):
        with CaptureQueriesContext(connection) as consultas:
            respuesta = self.client.get(reverse(nombre, args=args), params)
        self.assertEqual(respuesta.status_code, 200)
        return len(consultas)

    def medir(self):
        return {
            'inicio': self.consultas('explorar_inicio'),
            'categoria': self.consultas('explorar_categoria', 'ropa'),
            'busqueda': self.consultas('explorar_inicio', q='prueba'),
            'abierto': self.consultas('explorar_inicio', abierto='1'),
            'todo': self.consultas('explorar_categoria', 'ropa', q='prueba', abierto='1'),
            'ficha': self.consultas('explorar_negocio', 'masa00'),
        }

    def test_las_consultas_no_crecen_con_la_cantidad_de_negocios(self):
        self.poblar(2)
        pocos = self.medir()
        for i in range(2, 16):
            empresa, _ = self.activo(f'masa{i:02d}', self.ropa, 'Negocio de prueba')
            poner_horario(empresa, i % 2 == 0)
            if i % 3 == 0:
                dar_resena(empresa, 5)
            if i % 2 == 0:
                dar_premios(empresa)
        muchos = self.medir()
        self.assertEqual(muchos, pocos)

    def test_con_12_o_mas_negocios_el_tope_es_fijo(self):
        self.poblar(14)
        medidas = self.medir()
        self.assertGreater(Empresa.objects.filter(slug__startswith='masa').count(), directorio.POR_PAGINA)
        for nombre, total in medidas.items():
            self.assertLessEqual(total, 8, f'{nombre}: {total} consultas')

    def test_inicio_anonimo_exacto(self):
        self.poblar(14)
        # directorio abierto (1) + total por categoría (1) + categorías (1) + conteo del paginador (1) + página (1)
        with self.assertNumQueries(5):
            self.client.get(reverse('explorar_inicio'))

    def test_categoria_anonima_exacto(self):
        self.poblar(14)
        # directorio abierto (1) + categoría (1) + conteo del paginador (1) + página (1)
        with self.assertNumQueries(4):
            self.client.get(reverse('explorar_categoria', args=['ropa']))

    def test_segunda_pagina_no_agrega_consultas(self):
        self.poblar(14)
        self.assertEqual(self.consultas('explorar_inicio', pagina=2), self.consultas('explorar_inicio'))


class MovilPrimeroTests(BaseInsignias):
    def test_viewport_y_estilos_de_area_tactil(self):
        html = self.ver('explorar_inicio').content.decode()
        self.assertIn('name="viewport" content="width=device-width, initial-scale=1.0"', html)
        self.assertRegex(html, r'\.dir-tactil\s*\{[^}]*min-height:\s*44px')

    def test_todos_los_botones_y_enlaces_btn_son_tactiles(self):
        for i in range(directorio.POR_PAGINA + 1):
            self.activo(f'tienda{i:02d}', self.ropa)
        for respuesta in (self.ver('explorar_inicio'), self.ver('explorar_categoria', 'ropa'),
                          self.ver('explorar_negocio', 'alfa')):
            html = respuesta.content.decode()
            etiquetas = re.findall(r'<(?:a|button)\b[^>]*class="[^"]*\bbtn\b[^"]*"[^>]*>', html)
            self.assertTrue(etiquetas)
            for etiqueta in etiquetas:
                self.assertIn('dir-tactil', etiqueta, etiqueta)

    def test_el_buscador_y_la_casilla_tienen_etiqueta_y_son_grandes(self):
        html = self.ver('explorar_inicio').content.decode()
        self.assertIn('<label for="dir-q"', html)
        self.assertRegex(html, r'<label class="[^"]*form-check-label[^"]*dir-tactil[^"]*" for="dir-abierto"')
        self.assertRegex(html, r'<input[^>]*id="dir-q"[^>]*class="[^"]*dir-tactil')

    def test_las_tarjetas_ocupan_todo_el_ancho_en_pantalla_chica(self):
        self.assertIn('col-12 col-md-6 col-lg-4', self.ver('explorar_inicio').content.decode())

    def test_las_insignias_se_ajustan_sin_desbordar(self):
        html = self.ver('explorar_inicio').content.decode()
        self.assertRegex(html, r'<ul[^>]*class="[^"]*flex-wrap[^"]*"[^>]*aria-label="Garantías del negocio"')
        self.assertIn('overflow-wrap: anywhere', html)
