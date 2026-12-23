"""Mega sistema F5 (S12 de odd/tasks/mega-m1.md): cercanía.

- Ubicación del negocio (latitud/longitud en `FichaMega`) que edita su dueño en /negocio/mega/ubicacion/.
- /explorar/ publica la ubicación del LOCAL (dato público) y un botón ordena por cercanía EN EL NAVEGADOR.
- La ubicación entra en lo que bloquea la activación y en las alertas.

Todo se prueba por el cliente de pruebas (lo que recibe cada rol) y por los servicios públicos. El JS se prueba
de forma estructural y, si hay `node`, ejecutando sus funciones de distancia y orden.
"""
import json
import os
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from empresas.models import AjustesTienda
from empresas.testing import plan_con_modulos
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

from . import activacion, alertas
from .models import CambioMega, FichaMega
from .tests import CLAVE, MD5, TOAST, crear_negocio, crear_producto
from .tests_directorio import abrir_directorio

URL = '/negocio/mega/ubicacion/'
GUAYAQUIL = ('-2.170998', '-79.922359')
QUITO = ('-0.180653', '-78.467838')
JS_CERCANIA = Path(settings.BASE_DIR) / 'static' / 'megasistema' / 'cercania.js'


def ficha_de(empresa):
    return FichaMega.objects.filter(empresa=empresa).first()


def ubicacion_de(empresa):
    ficha = ficha_de(empresa)
    return (ficha.latitud, ficha.longitud) if ficha else None


def poner_ubicacion(empresa, lat=GUAYAQUIL[0], lng=GUAYAQUIL[1]):
    FichaMega.objects.update_or_create(
        empresa=empresa, defaults={'latitud': Decimal(lat), 'longitud': Decimal(lng)})


def sin_ubicacion(slug, **kw):
    """Negocio con horario y productos, pero sin ubicación (la ficha no existe)."""
    return crear_negocio(slug, ubicacion=False, **kw)


@override_settings(PASSWORD_HASHERS=MD5)
class BaseUbicacion(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superadmin = User.objects.create_superuser('super', 's@example.com', CLAVE)
        cls.empresa, cls.dueno = sin_ubicacion('panaderia')
        cls.otra, cls.dueno_otra = sin_ubicacion('zapateria')
        poner_ubicacion(cls.otra, *QUITO)
        cls.empleado_sin_cargo = User.objects.create_user('emp_sin_cargo', password=CLAVE)
        UserProfile.objects.update_or_create(
            user=cls.empleado_sin_cargo, defaults={'empresa': cls.empresa, 'rol': 'employee'})

    def empleado_con(self, permisos, nombre='emp_cargo'):
        modulo, _ = ModuloSaaS.objects.get_or_create(codigo='tienda', defaults={'nombre': 'Tienda'})
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre=f'Cargo {nombre}',
                                          permisos_detallados={'tienda': permisos})
        cargo.modulos_permitidos.add(modulo)
        usuario = User.objects.create_user(nombre, password=CLAVE)
        UserProfile.objects.update_or_create(user=usuario, defaults={
            'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo, 'onboarding_completado': True})
        return usuario

    def guardar(self, lat, lng, usuario=None, **extra):
        self.client.force_login(usuario or self.dueno)
        return self.client.post(URL, {'latitud': lat, 'longitud': lng, **extra})


class PantallaDelDuenoTests(BaseUbicacion):
    def test_la_url_tiene_nombre_propio(self):
        self.assertEqual(reverse('negocio_mega_ubicacion'), URL)

    def test_anonimo_va_al_login_y_no_escribe(self):
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])
        r = self.client.post(URL, {'latitud': GUAYAQUIL[0], 'longitud': GUAYAQUIL[1]})
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])
        self.assertIsNone(ficha_de(self.empresa))

    def test_el_dueno_ve_su_pantalla_con_mapa_formulario_y_csrf(self):
        self.client.force_login(self.dueno)
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertIn('data-mapa-direccion', html)
        self.assertIn('/static/js/mapa_direccion.js', html)
        self.assertIn('/static/vendor/leaflet-1.9.4/leaflet.js', html)
        self.assertIn('name="latitud"', html)
        self.assertIn('name="longitud"', html)
        self.assertIn('Usar mi ubicación', html)
        self.assertIn('Ubicación del negocio', html)

    def test_ver_la_pantalla_no_crea_la_ficha(self):
        self.client.force_login(self.dueno)
        self.client.get(URL)
        self.assertIsNone(ficha_de(self.empresa))

    def test_la_pantalla_muestra_la_ubicacion_guardada_con_punto_decimal(self):
        poner_ubicacion(self.empresa)
        self.client.force_login(self.dueno)
        html = self.client.get(URL).content.decode()
        self.assertIn('value="-2.170998"', html)
        self.assertIn('value="-79.922359"', html)

    def test_no_muestra_la_ubicacion_de_otro_negocio(self):
        self.client.force_login(self.dueno)
        html = self.client.get(URL).content.decode()
        self.assertNotIn(QUITO[0], html)
        self.assertNotIn(QUITO[1], html)

    def test_guardar_escribe_solo_la_ficha_de_su_negocio(self):
        r = self.guardar(*GUAYAQUIL)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], URL)
        self.assertEqual(ubicacion_de(self.empresa), (Decimal(GUAYAQUIL[0]), Decimal(GUAYAQUIL[1])))
        self.assertEqual(ubicacion_de(self.otra), (Decimal(QUITO[0]), Decimal(QUITO[1])))

    def test_el_negocio_sale_de_la_sesion_no_del_formulario(self):
        r = self.guardar(*GUAYAQUIL, empresa=self.otra.pk, empresa_id=self.otra.pk, ficha=ficha_de(self.otra).pk)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ubicacion_de(self.otra), (Decimal(QUITO[0]), Decimal(QUITO[1])))
        self.assertEqual(ubicacion_de(self.empresa), (Decimal(GUAYAQUIL[0]), Decimal(GUAYAQUIL[1])))

    def test_el_dueno_de_otro_negocio_edita_el_suyo_y_no_el_ajeno(self):
        self.guardar('-1.000000', '-2.000000', usuario=self.dueno_otra)
        self.assertEqual(ubicacion_de(self.otra), (Decimal('-1.000000'), Decimal('-2.000000')))
        self.assertIsNone(ficha_de(self.empresa))

    def test_guardar_confirma_con_un_mensaje_en_espanol(self):
        self.client.force_login(self.dueno)
        r = self.client.post(URL, {'latitud': GUAYAQUIL[0], 'longitud': GUAYAQUIL[1]}, follow=True)
        self.assertContains(r, 'Ubicación del negocio guardada.')

    def test_acepta_coma_decimal_espacios_y_redondea_a_seis_decimales(self):
        self.guardar(' -2,170998 ', '-79.9223594')
        self.assertEqual(ubicacion_de(self.empresa), (Decimal('-2.170998'), Decimal('-79.922359')))

    def test_los_limites_exactos_son_validos(self):
        for lat, lng in (('90', '180'), ('-90', '-180'), ('0', '0')):
            self.guardar(lat, lng)
            self.assertEqual(ubicacion_de(self.empresa), (Decimal(lat), Decimal(lng)), (lat, lng))

    def test_vaciar_los_dos_campos_quita_la_ubicacion(self):
        poner_ubicacion(self.empresa)
        r = self.guardar('', '')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ubicacion_de(self.empresa), (None, None))

    def test_guardar_crea_la_ficha_inactiva_cuando_no_existia(self):
        self.guardar(*GUAYAQUIL)
        self.assertIs(ficha_de(self.empresa).activo, False)

    def test_guardar_sin_csrf_se_rechaza(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.dueno)
        r = cliente.post(URL, {'latitud': GUAYAQUIL[0], 'longitud': GUAYAQUIL[1]})
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(ficha_de(self.empresa))

    def test_otros_metodos_no_escriben(self):
        self.client.force_login(self.dueno)
        for metodo in (self.client.put, self.client.delete, self.client.patch):
            r = metodo(URL, {'latitud': GUAYAQUIL[0], 'longitud': GUAYAQUIL[1]}, content_type='application/json')
            self.assertEqual(r.status_code, 405)
        self.assertIsNone(ficha_de(self.empresa))


class PermisosTests(BaseUbicacion):
    def test_empleado_sin_cargo_recibe_403_y_no_escribe(self):
        self.client.force_login(self.empleado_sin_cargo)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.post(URL, {'latitud': '1', 'longitud': '1'}).status_code, 403)
        self.assertIsNone(ficha_de(self.empresa))

    def test_empleado_con_cargo_solo_de_ver_recibe_403_y_no_escribe(self):
        usuario = self.empleado_con(['ver'])
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.post(URL, {'latitud': '1', 'longitud': '1'}).status_code, 403)
        self.assertIsNone(ficha_de(self.empresa))

    def test_empleado_con_permiso_de_editar_la_tienda_guarda_la_ubicacion_de_su_negocio(self):
        usuario = self.empleado_con(['ver', 'editar'])
        self.assertEqual(self.guardar(*GUAYAQUIL, usuario=usuario).status_code, 302)
        self.assertEqual(ubicacion_de(self.empresa), (Decimal(GUAYAQUIL[0]), Decimal(GUAYAQUIL[1])))
        self.assertEqual(ubicacion_de(self.otra), (Decimal(QUITO[0]), Decimal(QUITO[1])))

    def test_plan_sin_el_modulo_tienda_no_entra_ni_escribe(self):
        empresa, dueno = sin_ubicacion('sin-tienda', plan=plan_con_modulos('ventas'))
        self.client.force_login(dueno)
        self.assertEqual(self.client.get(URL).status_code, 302)
        self.client.post(URL, {'latitud': '1', 'longitud': '1'})
        self.assertIsNone(ficha_de(empresa))

    def test_el_superadmin_no_opera_dentro_de_un_negocio(self):
        self.client.force_login(self.superadmin)
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], reverse('dashboard_saas'))
        self.client.post(URL, {'latitud': '1', 'longitud': '1'})
        self.assertEqual(FichaMega.objects.count(), 1)  # solo la de la otra zapatería


class EnlaceEnElMenuTests(BaseUbicacion):
    ENLACE = f'href="{URL}"'

    def test_el_dueno_ve_el_enlace_y_se_resalta_en_su_pantalla(self):
        self.client.force_login(self.dueno)
        html = self.client.get(URL).content.decode()
        self.assertIn(self.ENLACE, html)
        self.assertRegex(html, rf'<a class="ds-link" href="{URL}" aria-current="page">')
        self.assertIn('Ubicación del negocio</span>', html)

    def test_el_enlace_esta_en_el_grupo_tienda_en_linea_en_otras_pantallas(self):
        self.client.force_login(self.dueno)
        self.assertIn(self.ENLACE, self.client.get(reverse('horarios_tienda')).content.decode())

    def test_el_empleado_que_solo_puede_ver_la_tienda_no_ve_el_enlace(self):
        self.client.force_login(self.empleado_con(['ver']))
        self.assertNotIn(self.ENLACE, self.client.get(reverse('lista_resenas')).content.decode())

    def test_el_superadmin_no_ve_el_enlace_del_dueno(self):
        self.client.force_login(self.superadmin)
        self.assertNotIn(self.ENLACE, self.client.get(reverse('mega_lista')).content.decode())


class RangosTests(BaseUbicacion):
    INVALIDOS = [
        ('90.000001', '0'), ('-90.000001', '0'), ('91', '0'), ('-91', '0'),
        ('0', '180.000001'), ('0', '-180.000001'), ('0', '181'), ('0', '-181'),
        ('abc', '0'), ('0', 'abc'), ('nan', '0'), ('0', 'NaN'), ('inf', '0'), ('0', '-Infinity'),
        ('1e2', '0'), ('٣', '0'), ('²', '0'), ('1' * 400, '0'), ('0x10', '0'), ('1.2.3', '0'),
    ]

    def test_valores_fuera_de_rango_o_no_numericos_se_rechazan_sin_escribir(self):
        poner_ubicacion(self.empresa)
        antes = ubicacion_de(self.empresa)
        for lat, lng in self.INVALIDOS:
            r = self.guardar(lat, lng)
            self.assertEqual(r.status_code, 200, (lat, lng))
            self.assertEqual(ubicacion_de(self.empresa), antes, (lat, lng))

    def test_rechazo_sin_ficha_previa_no_la_crea(self):
        for lat, lng in self.INVALIDOS:
            self.guardar(lat, lng)
        self.assertIsNone(ficha_de(self.empresa))

    def test_el_error_se_muestra_en_espanol_y_se_conserva_lo_escrito(self):
        r = self.guardar('95', '10')
        self.assertContains(r, 'La latitud debe estar entre -90 y 90.')
        self.assertContains(r, 'value="95"')
        r = self.guardar('10', '-200')
        self.assertContains(r, 'La longitud debe estar entre -180 y 180.')

    def test_solo_una_de_las_dos_se_rechaza(self):
        poner_ubicacion(self.empresa)
        antes = ubicacion_de(self.empresa)
        for lat, lng in (('1', ''), ('', '1')):
            r = self.guardar(lat, lng)
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, 'Escribe la latitud y la longitud, o déjalas vacías para quitar la ubicación.')
            self.assertEqual(ubicacion_de(self.empresa), antes)

    def test_la_base_tambien_rechaza_valores_fuera_de_rango(self):
        from django.core.exceptions import ValidationError
        ficha = FichaMega(empresa=self.empresa, latitud=Decimal('91'), longitud=Decimal('0'))
        with self.assertRaises(ValidationError) as ctx:
            ficha.full_clean()
        self.assertIn('latitud', ctx.exception.message_dict)
        ficha = FichaMega(empresa=self.empresa, latitud=Decimal('0'), longitud=Decimal('-181'))
        with self.assertRaises(ValidationError) as ctx:
            ficha.full_clean()
        self.assertIn('longitud', ctx.exception.message_dict)


class NoCambiaElEstadoTests(BaseUbicacion):
    def test_guardar_la_ubicacion_no_cambia_activo_ni_crea_historial(self):
        poner_ubicacion(self.empresa)
        r = activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.assertTrue(r.ok, r.mensaje)
        cambios = CambioMega.objects.count()
        self.guardar(*QUITO)
        self.assertIs(ficha_de(self.empresa).activo, True)
        self.assertEqual(CambioMega.objects.count(), cambios)
        self.assertEqual(ubicacion_de(self.empresa), (Decimal(QUITO[0]), Decimal(QUITO[1])))

    def test_guardar_la_ubicacion_de_un_negocio_inactivo_lo_deja_inactivo(self):
        self.guardar(*GUAYAQUIL)
        self.assertIs(ficha_de(self.empresa).activo, False)
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_el_formulario_no_acepta_activo_ni_categoria(self):
        self.guardar(*GUAYAQUIL, activo='on', categoria='1', descripcion_corta='hola')
        ficha = ficha_de(self.empresa)
        self.assertIs(ficha.activo, False)
        self.assertIsNone(ficha.categoria)
        self.assertEqual(ficha.descripcion_corta, '')

    def test_quitar_la_ubicacion_de_un_negocio_activo_no_lo_desactiva(self):
        poner_ubicacion(self.empresa)
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.guardar('', '')
        self.assertIs(ficha_de(self.empresa).activo, True)
        self.assertEqual(ubicacion_de(self.empresa), (None, None))


class BloqueoYFaltantesTests(BaseUbicacion):
    def entrar_super(self):
        self.client.force_login(self.superadmin)

    def test_faltantes_incluye_ubicacion_cuando_no_hay_ficha(self):
        codigos = [f['codigo'] for f in activacion.faltantes(self.empresa)]
        self.assertEqual(codigos, ['ubicacion'])

    def test_faltantes_se_vacia_al_cargar_la_ubicacion(self):
        poner_ubicacion(self.empresa)
        self.assertEqual(activacion.faltantes(self.empresa), [])

    def test_faltantes_la_pierde_al_quitar_la_ubicacion(self):
        poner_ubicacion(self.empresa)
        self.guardar('', '')
        self.assertEqual([f['codigo'] for f in activacion.faltantes(self.empresa)], ['ubicacion'])

    def test_el_orden_de_los_faltantes_es_horario_productos_ubicacion(self):
        vacio, _ = crear_negocio('vacio', horario=False, producto=False, ubicacion=False)
        self.assertEqual([f['codigo'] for f in activacion.faltantes(vacio)], ['horario', 'productos', 'ubicacion'])

    def test_activar_sin_ubicacion_se_bloquea_y_no_registra_nada(self):
        resultado = activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.assertFalse(resultado.ok)
        self.assertEqual(resultado.mensaje, TOAST)
        self.assertEqual([f['codigo'] for f in resultado.faltantes], ['ubicacion'])
        self.assertEqual(CambioMega.objects.count(), 0)
        self.assertIsNone(ficha_de(self.empresa))

    def test_activar_por_la_pantalla_sin_ubicacion_muestra_el_toast_general(self):
        self.entrar_super()
        r = self.client.post(reverse('mega_activar', args=[self.empresa.pk]), {'motivo': 'Piloto'}, follow=True)
        self.assertEqual(r.redirect_chain[-1][0], reverse('mega_ficha', args=[self.empresa.pk]))
        self.assertIn(TOAST, [m for m in re.findall(r"showDjangoToast\('([^']*)'", r.content.decode())])
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_la_ficha_del_superadmin_lista_la_ubicacion_como_faltante(self):
        self.entrar_super()
        r = self.client.get(reverse('mega_ficha', args=[self.empresa.pk]))
        self.assertContains(r, 'Falta cargar la ubicación del negocio en el mapa')

    def test_la_ficha_completa_ya_no_la_lista(self):
        poner_ubicacion(self.empresa)
        self.entrar_super()
        r = self.client.get(reverse('mega_ficha', args=[self.empresa.pk]))
        self.assertNotContains(r, 'Falta cargar la ubicación')
        self.assertContains(r, 'horario, productos y ubicación')

    def test_activar_con_horario_productos_y_ubicacion_funciona(self):
        self.guardar(*GUAYAQUIL)
        resultado = activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.assertTrue(resultado.ok, resultado.mensaje)
        self.assertIs(ficha_de(self.empresa).activo, True)

    def test_la_lista_filtra_por_faltantes_incluyendo_la_ubicacion(self):
        self.entrar_super()
        con = self.client.get(reverse('mega_lista'), {'faltantes': '1'}).content.decode()
        sin = self.client.get(reverse('mega_lista'), {'faltantes': '0'}).content.decode()
        self.assertIn(reverse('mega_ficha', args=[self.empresa.pk]), con)
        self.assertNotIn(reverse('mega_ficha', args=[self.otra.pk]), con)
        self.assertIn(reverse('mega_ficha', args=[self.otra.pk]), sin)
        self.assertNotIn(reverse('mega_ficha', args=[self.empresa.pk]), sin)

    def test_la_lista_nombra_la_ubicacion_como_faltante(self):
        self.entrar_super()
        self.assertContains(self.client.get(reverse('mega_lista')), 'Ubicación')


class AlertaSinUbicacionTests(BaseUbicacion):
    def codigos(self, empresa):
        return [a.codigo for a in alertas.abiertas() if a.empresa_id == empresa.pk]

    def test_la_alerta_aparece_sin_ubicacion_y_no_en_el_negocio_que_la_tiene(self):
        self.assertIn('sin_ubicacion', self.codigos(self.empresa))
        self.assertNotIn('sin_ubicacion', self.codigos(self.otra))

    def test_la_alerta_aparece_en_la_pantalla_y_en_la_ficha(self):
        self.client.force_login(self.superadmin)
        r = self.client.get(reverse('mega_alertas'))
        self.assertContains(r, 'data-alerta="sin_ubicacion"')
        self.assertContains(r, 'Sin ubicación')
        r = self.client.get(reverse('mega_ficha', args=[self.empresa.pk]))
        self.assertContains(r, 'data-alerta="sin_ubicacion"')

    def test_desaparece_al_cargar_la_ubicacion_y_vuelve_al_quitarla(self):
        self.guardar(*GUAYAQUIL)
        self.assertNotIn('sin_ubicacion', self.codigos(self.empresa))
        self.client.force_login(self.superadmin)
        self.assertNotContains(self.client.get(reverse('mega_alertas')),
                               f'data-alerta="sin_ubicacion" data-negocio="{self.empresa.slug}"')
        self.guardar('', '')
        self.assertIn('sin_ubicacion', self.codigos(self.empresa))

    def test_las_alertas_siguen_pidiendo_dos_consultas(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for n in range(4):
            sin_ubicacion(f'extra{n}')
        with CaptureQueriesContext(connection) as consultas:
            alertas.abiertas()
        self.assertEqual(len(consultas), 2)


class ExplorarPublicaLaUbicacionDelLocalTests(BaseUbicacion):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        poner_ubicacion(cls.empresa)
        cls.sin, _ = sin_ubicacion('sinmapa')
        cls.oculto, cls.dueno_oculto = sin_ubicacion('oculto')
        poner_ubicacion(cls.oculto, '-3.333333', '-77.777777')
        # `sinmapa` solo se activa con ubicación: se le da, se activa y se le quita (queda visible y sin mapa).
        poner_ubicacion(cls.sin, '5', '5')
        for empresa in (cls.empresa, cls.otra, cls.sin):
            assert activacion.cambiar(empresa, cls.superadmin, True, 'Piloto').ok
        FichaMega.objects.filter(empresa=cls.sin).update(latitud=None, longitud=None)

    def setUp(self):
        abrir_directorio(True)

    def pagina(self, nombre='explorar_inicio', *args):
        return Client().get(reverse(nombre, args=args)).content.decode()

    def test_publica_data_lat_y_data_lng_de_los_negocios_visibles_con_punto_decimal(self):
        html = self.pagina()
        self.assertIn(f'data-lat="{GUAYAQUIL[0]}"', html)
        self.assertIn(f'data-lng="{GUAYAQUIL[1]}"', html)
        self.assertIn(f'data-lat="{QUITO[0]}"', html)
        self.assertIn(f'data-lng="{QUITO[1]}"', html)

    def test_cada_tarjeta_lleva_sus_propias_coordenadas(self):
        html = self.pagina()
        bloque = re.search(r'<div[^>]*data-cercania-item[^>]*>(?=\s*<article[^>]*data-negocio="panaderia")', html)
        self.assertIsNotNone(bloque)
        self.assertIn(f'data-lat="{GUAYAQUIL[0]}"', bloque.group(0))
        self.assertIn(f'data-lng="{GUAYAQUIL[1]}"', bloque.group(0))

    def test_el_negocio_sin_ubicacion_aparece_sin_coordenadas(self):
        html = self.pagina()
        self.assertIn('data-negocio="sinmapa"', html)
        pieza = re.search(r'<div[^>]*data-cercania-item[^>]*>(?=\s*<article[^>]*data-negocio="sinmapa")', html)
        self.assertIsNotNone(pieza)
        self.assertNotIn('data-lat=', pieza.group(0))
        self.assertNotIn('data-lng=', pieza.group(0))

    def test_un_negocio_no_visible_no_publica_sus_coordenadas(self):
        for html in (self.pagina(), self.pagina('explorar_categoria', *[self.crear_categoria()])):
            self.assertNotIn('-3.333333', html)
            self.assertNotIn('-77.777777', html)
            self.assertNotIn('data-negocio="oculto"', html)

    def test_un_negocio_suspendido_no_publica_sus_coordenadas(self):
        self.otra.activa = False
        self.otra.save(update_fields=['activa'])
        html = self.pagina()
        self.assertNotIn(QUITO[0], html)
        self.assertNotIn(QUITO[1], html)

    def test_las_paginas_de_categoria_tambien_publican_las_coordenadas(self):
        slug = self.crear_categoria(con=[self.empresa])
        html = self.pagina('explorar_categoria', slug)
        self.assertIn(f'data-lat="{GUAYAQUIL[0]}"', html)

    def crear_categoria(self, con=()):
        from .models import CategoriaMega
        categoria, _ = CategoriaMega.objects.get_or_create(slug='comida', defaults={'nombre': 'Comida'})
        for empresa in con:
            FichaMega.objects.filter(empresa=empresa).update(categoria=categoria)
        return categoria.slug

    def test_la_pagina_no_publica_datos_personales_del_dueno(self):
        usuario = self.dueno
        usuario.email = 'dueno-privado@example.com'
        usuario.save(update_fields=['email'])
        html = self.pagina()
        self.assertNotIn('dueno-privado@example.com', html)
        self.assertNotIn(self.dueno.username, html)

    def test_trae_el_boton_ordenar_por_cercania_y_el_script_propio(self):
        html = self.pagina()
        self.assertIn('Ordenar por cercanía', html)
        self.assertIn('data-cercania-boton', html)
        self.assertIn('data-cercania-estado', html)
        self.assertIn('/static/megasistema/cercania.js', html)

    def test_la_pagina_no_pide_el_gps_por_si_sola(self):
        html = self.pagina()
        self.assertNotIn('getCurrentPosition', html)
        self.assertNotIn('watchPosition', html)

    def test_la_politica_de_permisos_permite_el_gps_solo_del_mismo_origen(self):
        self.client.force_login(self.dueno)
        for respuesta in (Client().get(reverse('explorar_inicio')), self.client.get(URL)):
            self.assertIn('geolocation=(self)', respuesta['Permissions-Policy'])

    def test_con_el_directorio_cerrado_no_publica_nada(self):
        abrir_directorio(False)
        r = Client().get(reverse('explorar_inicio'))
        self.assertEqual(r.status_code, 404)
        self.assertNotIn(GUAYAQUIL[0], r.content.decode())


def _codigo_js():
    """El JS sin comentarios (para no confundir una explicación con una llamada)."""
    texto = JS_CERCANIA.read_text(encoding='utf-8')
    texto = re.sub(r'/\*.*?\*/', '', texto, flags=re.S)
    return re.sub(r'(?m)^\s*//.*$|(?<=[;{}\s])//[^\n]*$', '', texto)


class JsDeCercaniaTests(TestCase):
    def test_el_archivo_existe(self):
        self.assertTrue(JS_CERCANIA.is_file(), JS_CERCANIA)

    def test_la_ubicacion_del_comprador_nunca_sale_del_navegador(self):
        codigo = _codigo_js().lower()
        for prohibido in ('fetch', 'xmlhttprequest', 'sendbeacon', 'websocket', 'eventsource', 'localstorage',
                          'sessionstorage', 'indexeddb', 'document.cookie', '.submit', 'new image', 'formdata',
                          'location.href', 'location.search', 'location.assign', 'location.replace',
                          'history.pushstate', 'history.replacestate', 'window.open', '.send(', 'postmessage',
                          'import(', 'importscripts', 'createelement(\'script', 'createelement("script',
                          'createelement(\'img', 'createelement("img', 'createelement(\'iframe',
                          'createelement("iframe', '.src', 'setattribute(\'src', 'setattribute("src',
                          'setattribute(\'href', 'setattribute("href', '.action', 'eval(', 'new function'):
            self.assertNotIn(prohibido, codigo, prohibido)

    def test_nunca_escribe_las_coordenadas_del_comprador_en_el_documento(self):
        codigo = _codigo_js()
        # Solo escribe la distancia (texto) y el estado; los atributos que toca son los de orden y visibilidad.
        escritos = set(re.findall(r"setAttribute\(\s*['\"]([^'\"]+)['\"]", codigo))
        self.assertLessEqual(escritos, set())
        self.assertNotRegex(codigo, r'dataset\.(lat|lng)\s*=')

    def test_el_gps_se_pide_solo_dentro_del_clic_del_boton(self):
        codigo = _codigo_js()
        self.assertEqual(codigo.count('getCurrentPosition'), 1)
        self.assertNotIn('watchPosition', codigo)
        clic = codigo.index("addEventListener('click'")
        self.assertGreater(codigo.index('getCurrentPosition'), clic)
        # Ninguna llamada a getCurrentPosition fuera de una función (nada se ejecuta al cargar).
        antes = codigo[:clic]
        self.assertNotIn('getCurrentPosition', antes)

    def test_tiene_los_mensajes_para_sin_gps_y_permiso_negado(self):
        codigo = JS_CERCANIA.read_text(encoding='utf-8')
        self.assertIn('no permite obtener tu ubicación', codigo)
        self.assertIn('No diste permiso', codigo)
        self.assertIn('lista normal', codigo)

    def test_respeta_prefers_reduced_motion_o_no_anima(self):
        codigo = _codigo_js()
        animaciones = ('requestanimationframe', '.animate(', 'transition', 'scrollintoview', 'behavior')
        if any(a in codigo.lower() for a in animaciones):
            self.assertIn('prefers-reduced-motion', codigo)

    def _node(self, programa):
        node = shutil.which('node')
        if not node:
            self.skipTest('node no está disponible')
        r = subprocess.run([node, '-e', programa], capture_output=True, text=True, timeout=60,
                           env={**os.environ, 'RUTA': str(JS_CERCANIA)})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_la_distancia_haversine_coincide_con_valores_conocidos(self):
        salida = self._node("""
            const c = require(process.env.RUTA);
            console.log(JSON.stringify({
              mismo: c.distanciaKm(-2.17, -79.92, -2.17, -79.92),
              gye_uio: c.distanciaKm(-2.170998, -79.922359, -0.180653, -78.467838),
              polo: c.distanciaKm(90, 0, -90, 0),
              meridiano: c.distanciaKm(0, 179.5, 0, -179.5)
            }));
        """)
        self.assertAlmostEqual(salida['mismo'], 0, places=6)
        self.assertAlmostEqual(salida['gye_uio'], 274.1, delta=0.5)  # 221,3 km al norte y 161,7 km al este
        self.assertAlmostEqual(salida['polo'], 20015.1, delta=10)
        self.assertAlmostEqual(salida['meridiano'], 111.19, delta=0.5)

    def test_ordena_por_distancia_y_deja_al_final_a_los_que_no_tienen_ubicacion(self):
        salida = self._node("""
            const c = require(process.env.RUTA);
            const negocios = [
              {id: 'sin1', lat: null, lng: null},
              {id: 'quito', lat: -0.180653, lng: -78.467838},
              {id: 'invalido', lat: NaN, lng: 10},
              {id: 'cerca', lat: -2.18, lng: -79.9},
              {id: 'sin2'},
              {id: 'lejos', lat: 40.4, lng: -3.7},
              {id: 'igual_a', lat: -2.18, lng: -79.9}
            ];
            const r = c.ordenar(negocios, -2.170998, -79.922359);
            console.log(JSON.stringify(r.map(x => x.id)));
        """)
        self.assertEqual(salida, ['cerca', 'igual_a', 'quito', 'lejos', 'sin1', 'invalido', 'sin2'])

    def test_ordenar_no_modifica_la_lista_original(self):
        salida = self._node("""
            const c = require(process.env.RUTA);
            const original = [{id: 'b', lat: 10, lng: 10}, {id: 'a', lat: 0, lng: 0}];
            c.ordenar(original, 0, 0);
            console.log(JSON.stringify(original.map(x => x.id)));
        """)
        self.assertEqual(salida, ['b', 'a'])

    def test_leer_coordenadas_descarta_texto_y_fuera_de_rango(self):
        salida = self._node("""
            const c = require(process.env.RUTA);
            console.log(JSON.stringify([c.coordenada('-2.170998', 90), c.coordenada('abc', 90),
              c.coordenada('', 90), c.coordenada(null, 90), c.coordenada('95', 90), c.coordenada('-180.5', 180)]));
        """)
        self.assertEqual(salida, [-2.170998, None, None, None, None, None])
