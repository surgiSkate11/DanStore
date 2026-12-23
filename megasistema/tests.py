"""Mega sistema F1 (S1–S5 de odd/tasks/mega-m1.md): activador con registro, solo superadmin.

Todo se prueba por el cliente de pruebas (lo que recibe cada rol) y por los servicios públicos
`activacion.cambiar` y `activacion.faltantes`.
"""
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from unittest import mock

from django.db import IntegrityError, connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from empresas.models import AjustesTienda, Empresa, SuscripcionEmpresa
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from productos.models import Producto, TipoProducto
from usuarios.models import UserProfile

from . import activacion
from .models import AjustesMega, CambioMega, CategoriaMega, FichaMega, escritura_del_servicio

CLAVE = 'Clave-prueba-123'
TOAST = 'Falta completar datos del negocio para activarlo'
MD5 = ['django.contrib.auth.hashers.MD5PasswordHasher']  # el hash por defecto tarda ~2,6 s


def crear_negocio(slug, horario=True, producto=True, plan=None, suscripcion=True, ubicacion=True):
    """Empresa con dueño y, según se pida, horario confirmado, un producto vendible y la ubicación (F5).

    Los tres datos que exige la activación vienen por defecto; con `ubicacion=False` no se crea ni la ficha.
    """
    empresa, dueno = crear_empresa_con_dueno(slug, suscripcion=suscripcion, plan=plan)
    if horario:
        AjustesTienda.de(empresa).confirmar_horario()
    if producto:
        crear_producto(empresa)
    if ubicacion:
        FichaMega.objects.update_or_create(
            empresa=empresa, defaults={'latitud': Decimal('-2.170998'), 'longitud': Decimal('-79.922359')})
    return empresa, dueno


def crear_producto(empresa, nombre='Pan', stock=5, estado='disponible'):
    tipo, _ = TipoProducto.objects.get_or_create(empresa=empresa, nombre='General')
    return Producto.objects.create(
        empresa=empresa, nombre=nombre, tipo_producto=tipo,
        precio=Decimal('1'), stock=stock, estado=estado)


@override_settings(PASSWORD_HASHERS=MD5)
class BaseMega(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superadmin = User.objects.create_superuser('super', 's@example.com', CLAVE)
        cls.empresa, cls.dueno = crear_negocio('panaderia')
        cls.empleado = User.objects.create_user('empleado_pan', password=CLAVE)
        UserProfile.objects.update_or_create(
            user=cls.empleado, defaults={'empresa': cls.empresa, 'rol': 'employee'})

    def sin_ficha(self, empresa=None):
        """Quita la ficha (con su ubicación) que `crear_negocio` ya dejó: para probar su creación desde cero."""
        FichaMega.objects.filter(empresa=empresa or self.empresa).delete()

    def entrar(self, usuario=None):
        self.client.force_login(usuario or self.superadmin)

    def pedir(self, nombre, *args, **extra):
        return self.client.post(reverse(nombre, args=args), extra)

    def mensajes(self, respuesta):
        """Textos de los toasts que la página pinta con showDjangoToast (el aviso general del sistema)."""
        html = respuesta.content.decode()
        # escapejs deja los acentos tal cual y solo escapa comillas, <, > y similares como \uXXXX
        return [re.sub(r'\\u([0-9A-Fa-f]{4})', lambda m: chr(int(m.group(1), 16)), t)
                for t in re.findall(r"showDjangoToast\('([^']*)', '[^']*'\)", html)]


class ModelosTests(BaseMega):
    def test_ajustes_publico_arranca_apagado(self):
        self.assertIs(AjustesMega.objects.create().publico, False)
        self.assertIs(AjustesMega.de().publico, False)

    def test_ajustes_es_una_sola_fila(self):
        AjustesMega.de()
        AjustesMega.de()
        self.assertEqual(AjustesMega.objects.count(), 1)

    def test_categoria_slug_unico_y_orden_por_orden_y_nombre(self):
        CategoriaMega.objects.create(nombre='Ropa', slug='ropa', orden=2)
        CategoriaMega.objects.create(nombre='Comida', slug='comida', orden=1)
        self.assertEqual([c.slug for c in CategoriaMega.objects.all()], ['comida', 'ropa'])
        self.assertTrue(CategoriaMega.objects.get(slug='ropa').activa)
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            CategoriaMega.objects.create(nombre='Otra', slug='ropa')

    def test_ficha_nace_inactiva_y_sin_categoria(self):
        self.sin_ficha()
        ficha = FichaMega.objects.create(empresa=self.empresa)
        self.assertFalse(ficha.activo)
        self.assertIsNone(ficha.categoria)
        self.assertEqual(ficha.descripcion_corta, '')

    def test_cambio_no_se_edita_ni_se_borra(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        cambio = CambioMega.objects.get()
        cambio.motivo = 'Otro motivo'
        with self.assertRaises(ValueError):
            cambio.save()
        with self.assertRaises(ValueError):
            cambio.delete()
        cambio.refresh_from_db()
        self.assertEqual(cambio.motivo, 'Piloto')
        self.assertEqual(CambioMega.objects.count(), 1)

    def test_cambio_sigue_si_se_borra_la_empresa_o_el_usuario(self):
        empresa, _ = crear_negocio('efimera')
        activacion.cambiar(empresa, self.superadmin, True, 'Piloto')
        empresa.delete()
        self.superadmin.delete()
        cambio = CambioMega.objects.get()
        self.assertIsNone(cambio.empresa)
        self.assertIsNone(cambio.usuario)
        self.assertEqual(cambio.empresa_slug, 'efimera')
        self.assertEqual(cambio.empresa_nombre, 'Efimera')
        self.assertEqual(cambio.usuario_nombre, 'super')

    def test_cambio_exige_motivo(self):
        from django.core.exceptions import ValidationError
        with escritura_del_servicio(), self.assertRaises(ValidationError):
            CambioMega.objects.create(
                empresa=self.empresa, empresa_nombre='x', empresa_slug='x',
                accion='activar', motivo='   ')
        self.assertEqual(CambioMega.objects.count(), 0)


class FaltantesTests(BaseMega):
    def codigos(self, empresa):
        return [f['codigo'] for f in activacion.faltantes(empresa)]

    def test_completo_no_falta_nada(self):
        self.assertEqual(activacion.faltantes(self.empresa), [])

    def test_sin_horario_confirmado(self):
        empresa, _ = crear_negocio('sinhorario', horario=False)
        self.assertEqual(self.codigos(empresa), ['horario'])

    def test_abrir_horarios_sin_guardar_no_confirma(self):
        empresa, _ = crear_negocio('soloabre', horario=False)
        AjustesTienda.de(empresa)  # crear los ajustes no confirma el horario
        self.assertEqual(self.codigos(empresa), ['horario'])

    def test_sin_productos(self):
        empresa, _ = crear_negocio('sinproductos', producto=False)
        self.assertEqual(self.codigos(empresa), ['productos'])

    def test_producto_agotado_o_vendido_no_cuenta(self):
        empresa, _ = crear_negocio('agotado', producto=False)
        crear_producto(empresa, 'Agotado', stock=0)
        crear_producto(empresa, 'Vendido', stock=3, estado='vendido')
        crear_producto(empresa, 'Reservado', stock=3, estado='reservado')
        self.assertEqual(self.codigos(empresa), ['productos'])
        crear_producto(empresa, 'Bueno', stock=1)
        self.assertEqual(self.codigos(empresa), [])

    def test_faltan_los_dos_en_orden(self):
        empresa, _ = crear_negocio('vacio', horario=False, producto=False)
        self.assertEqual(self.codigos(empresa), ['horario', 'productos'])
        for faltante in activacion.faltantes(empresa):
            self.assertTrue(faltante['texto'])

    def test_no_mezcla_datos_de_otro_negocio(self):
        # El otro negocio tiene horario y productos; este no: no debe heredarlos.
        otra, _ = crear_negocio('otra')
        vacio, _ = crear_negocio('vacio2', horario=False, producto=False)
        self.assertEqual(activacion.faltantes(otra), [])
        self.assertEqual(self.codigos(vacio), ['horario', 'productos'])


class ServicioCambiarTests(BaseMega):
    def test_activar_sin_faltantes_activa_y_registra(self):
        antes = timezone.now()
        resultado = activacion.cambiar(self.empresa, self.superadmin, True, '  Piloto cerrado  ')
        self.assertTrue(resultado.ok)
        self.assertTrue(FichaMega.objects.get(empresa=self.empresa).activo)
        cambio = CambioMega.objects.get()
        self.assertEqual(cambio.accion, 'activar')
        self.assertEqual(cambio.motivo, 'Piloto cerrado')
        self.assertEqual(cambio.empresa, self.empresa)
        self.assertEqual((cambio.empresa_nombre, cambio.empresa_slug), ('Panaderia', 'panaderia'))
        self.assertEqual((cambio.usuario, cambio.usuario_nombre), (self.superadmin, 'super'))
        self.assertEqual(cambio.plan_nombre, self.empresa.suscripcion.plan.nombre)
        self.assertGreaterEqual(cambio.creado, antes)
        self.assertLessEqual(cambio.creado, timezone.now())

    def test_activar_con_faltantes_no_activa_ni_registra(self):
        empresa, _ = crear_negocio('incompleto', horario=False)
        resultado = activacion.cambiar(empresa, self.superadmin, True, 'Piloto')
        self.assertFalse(resultado.ok)
        self.assertEqual([f['codigo'] for f in resultado.faltantes], ['horario'])
        self.assertEqual(resultado.mensaje, TOAST)
        self.assertFalse(FichaMega.objects.filter(empresa=empresa, activo=True).exists())
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_motivo_obligatorio_vacio_o_solo_espacios(self):
        for motivo in ('', '   ', '\n\t', None):
            resultado = activacion.cambiar(self.empresa, self.superadmin, True, motivo)
            self.assertFalse(resultado.ok, repr(motivo))
            self.assertEqual(resultado.mensaje, 'Escribe el motivo del cambio.')
        self.assertFalse(FichaMega.objects.filter(activo=True).exists())
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_desactivar_registra(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        resultado = activacion.cambiar(self.empresa, self.superadmin, False, 'Pidió salir')
        self.assertTrue(resultado.ok)
        self.assertFalse(FichaMega.objects.get(empresa=self.empresa).activo)
        self.assertEqual(list(CambioMega.objects.order_by('id').values_list('accion', 'motivo')),
                         [('activar', 'Piloto'), ('desactivar', 'Pidió salir')])

    def test_desactivar_no_exige_completar_datos(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        AjustesTienda.objects.filter(empresa=self.empresa).update(horario_confirmado_en=None)
        Producto.objects.filter(empresa=self.empresa).delete()
        self.assertTrue(activacion.cambiar(self.empresa, self.superadmin, False, 'Se quedó sin datos').ok)

    def test_repetir_el_mismo_estado_no_registra_nada(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        resultado = activacion.cambiar(self.empresa, self.superadmin, True, 'Otra vez')
        self.assertFalse(resultado.ok)
        self.assertEqual(resultado.mensaje, 'El negocio ya está activo en el mega sistema.')
        resultado = activacion.cambiar(self.empresa, self.superadmin, False, 'Fuera')
        resultado = activacion.cambiar(self.empresa, self.superadmin, False, 'Otra vez')
        self.assertFalse(resultado.ok)
        self.assertEqual(resultado.mensaje, 'El negocio ya está desactivado en el mega sistema.')
        self.assertEqual(CambioMega.objects.count(), 2)

    def test_no_activa_si_la_tienda_no_esta_abierta(self):
        plan = plan_con_modulos('ventas', nombre='Sin tienda')
        sin_modulo, _ = crear_negocio('sinmodulo', plan=plan)
        vencida, _ = crear_negocio('vencida')
        SuscripcionEmpresa.objects.filter(empresa=vencida).update(
            fecha_vencimiento=timezone.now() - timedelta(days=1))
        sin_suscripcion, _ = crear_negocio('sinsuscripcion', suscripcion=False)
        suspendida, _ = crear_negocio('suspendida')
        Empresa.objects.filter(pk=suspendida.pk).update(activa=False)
        for slug in ('sinmodulo', 'vencida', 'sinsuscripcion', 'suspendida'):
            empresa = Empresa.objects.get(slug=slug)
            resultado = activacion.cambiar(empresa, self.superadmin, True, 'Piloto')
            self.assertFalse(resultado.ok, slug)
            self.assertEqual(
                resultado.mensaje,
                'El negocio no tiene acceso activo o su plan no incluye la tienda en línea.', slug)
        self.assertEqual(CambioMega.objects.count(), 0)
        self.assertFalse(FichaMega.objects.filter(activo=True).exists())


class AccesoTests(BaseMega):
    def urls(self):
        e = self.empresa.pk
        return {
            'mega_lista': reverse('mega_lista'),
            'mega_ficha': reverse('mega_ficha', args=[e]),
            'mega_historial': reverse('mega_historial'),
        }

    def test_las_rutas_son_las_pedidas(self):
        self.assertEqual(reverse('mega_lista'), '/saas/mega/')
        self.assertEqual(reverse('mega_ficha', args=[7]), '/saas/mega/7/')
        self.assertEqual(reverse('mega_activar', args=[7]), '/saas/mega/7/activar/')
        self.assertEqual(reverse('mega_desactivar', args=[7]), '/saas/mega/7/desactivar/')
        self.assertEqual(reverse('mega_historial'), '/saas/mega/historial/')

    def test_superadmin_entra_a_las_pantallas(self):
        self.entrar()
        for nombre, url in self.urls().items():
            self.assertEqual(self.client.get(url).status_code, 200, nombre)

    def test_anonimo_va_al_login_y_no_cambia_nada(self):
        for nombre, url in self.urls().items():
            respuesta = self.client.get(url)
            self.assertEqual(respuesta.status_code, 302, nombre)
            self.assertIn('/login/', respuesta['Location'])
        respuesta = self.pedir('mega_activar', self.empresa.pk, motivo='Piloto')
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_dueno_y_empleado_reciben_403_y_no_cambian_nada(self):
        self.sin_ficha()
        for usuario in (self.dueno, self.empleado):
            self.entrar(usuario)
            for nombre, url in self.urls().items():
                self.assertEqual(self.client.get(url).status_code, 403, f'{usuario} {nombre}')
            for accion in ('mega_activar', 'mega_desactivar'):
                self.assertEqual(self.pedir(accion, self.empresa.pk, motivo='Piloto').status_code, 403)
            self.assertEqual(self.client.post(reverse('mega_ficha_categoria', args=[self.empresa.pk]),
                                              {'categoria': ''}).status_code, 403)
        self.assertEqual(CambioMega.objects.count(), 0)
        self.assertEqual(FichaMega.objects.count(), 0)

    def test_dueno_no_ve_nada_de_otro_negocio(self):
        otra, _ = crear_negocio('zzquimera')
        activacion.cambiar(otra, self.superadmin, True, 'Piloto secreto')
        self.entrar(self.dueno)
        for url in (reverse('mega_ficha', args=[otra.pk]), reverse('mega_lista'), reverse('mega_historial')):
            respuesta = self.client.get(url)
            self.assertEqual(respuesta.status_code, 403)
            self.assertNotContains(respuesta, 'Piloto secreto', status_code=403)
            self.assertNotContains(respuesta, 'zzquimera', status_code=403)

    def test_activar_y_desactivar_solo_aceptan_post(self):
        self.entrar()
        for accion in ('mega_activar', 'mega_desactivar'):
            for metodo in ('get', 'put', 'delete'):
                respuesta = getattr(self.client, metodo)(reverse(accion, args=[self.empresa.pk]))
                self.assertEqual(respuesta.status_code, 405, f'{accion} {metodo}')
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_activar_exige_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.superadmin)
        respuesta = cliente.post(reverse('mega_activar', args=[self.empresa.pk]), {'motivo': 'Piloto'})
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(CambioMega.objects.count(), 0)
        self.assertFalse(FichaMega.objects.filter(activo=True).exists())

    def test_la_ficha_lleva_formularios_con_csrf_y_motivo(self):
        self.entrar()
        html = self.client.get(reverse('mega_ficha', args=[self.empresa.pk])).content.decode()
        for accion in ('mega_activar',):
            formulario = re.search(
                r'<form[^>]+action="%s"[^>]*>.*?</form>' % re.escape(reverse(accion, args=[self.empresa.pk])),
                html, re.S)
            self.assertIsNotNone(formulario, accion)
            self.assertIn('csrfmiddlewaretoken', formulario.group(0))
            self.assertIn('name="motivo"', formulario.group(0))
            self.assertIn('required', formulario.group(0))

    def test_negocio_inexistente_da_404(self):
        self.entrar()
        self.assertEqual(self.client.get(reverse('mega_ficha', args=[99999])).status_code, 404)
        self.assertEqual(self.pedir('mega_activar', 99999, motivo='x').status_code, 404)


class ActivarPorVistaTests(BaseMega):
    def test_activar_con_faltantes_muestra_el_texto_exacto_y_no_cambia_nada(self):
        empresa, _ = crear_negocio('incompleta', horario=False, producto=False)
        self.entrar()
        respuesta = self.pedir('mega_activar', empresa.pk, motivo='Piloto')
        self.assertRedirects(respuesta, reverse('mega_ficha', args=[empresa.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(CambioMega.objects.count(), 0)
        self.assertFalse(FichaMega.objects.filter(empresa=empresa, activo=True).exists())
        pagina = self.client.get(respuesta['Location'])
        self.assertIn(TOAST, self.mensajes(pagina))
        # el toast general del sistema lo pinta con showDjangoToast
        self.assertContains(pagina, "showDjangoToast('%s'" % TOAST)
        # la ficha lista lo que falta
        self.assertContains(pagina, 'Falta confirmar el horario de atención')
        self.assertContains(pagina, 'Falta al menos un producto disponible con existencias')

    def test_activar_sin_faltantes_activa_registra_y_vuelve_a_la_ficha(self):
        self.entrar()
        respuesta = self.pedir('mega_activar', self.empresa.pk, motivo='Piloto cerrado')
        self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]),
                             fetch_redirect_response=False)
        self.assertTrue(FichaMega.objects.get(empresa=self.empresa).activo)
        cambio = CambioMega.objects.get()
        self.assertEqual((cambio.accion, cambio.motivo, cambio.usuario), ('activar', 'Piloto cerrado', self.superadmin))
        pagina = self.client.get(respuesta['Location'])
        self.assertContains(pagina, 'Piloto cerrado')  # el historial del negocio
        self.assertTrue(any('activ' in m.lower() for m in self.mensajes(pagina)))

    def test_sin_motivo_mensaje_claro_y_no_cambia_nada(self):
        self.entrar()
        for motivo in ('', '    '):
            respuesta = self.pedir('mega_activar', self.empresa.pk, motivo=motivo)
            self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]),
                             fetch_redirect_response=False)
            pagina = self.client.get(respuesta['Location'])
            self.assertIn('Escribe el motivo del cambio.', self.mensajes(pagina))
        respuesta = self.pedir('mega_activar', self.empresa.pk)  # ni siquiera viene el campo
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(CambioMega.objects.count(), 0)
        self.assertFalse(FichaMega.objects.filter(activo=True).exists())

    def test_desactivar_por_vista_registra(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.entrar()
        respuesta = self.pedir('mega_desactivar', self.empresa.pk, motivo='Cerrado por vacaciones')
        self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]),
                             fetch_redirect_response=False)
        self.assertFalse(FichaMega.objects.get(empresa=self.empresa).activo)
        self.assertEqual(CambioMega.objects.order_by('-id').first().accion, 'desactivar')
        self.assertEqual(CambioMega.objects.count(), 2)

    def test_desactivar_sin_motivo_no_cambia_nada(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.entrar()
        self.pedir('mega_desactivar', self.empresa.pk, motivo=' ')
        self.assertTrue(FichaMega.objects.get(empresa=self.empresa).activo)
        self.assertEqual(CambioMega.objects.count(), 1)

    def test_el_motivo_se_muestra_escapado(self):
        self.entrar()
        self.pedir('mega_activar', self.empresa.pk, motivo='<script>alert(1)</script>')
        html = self.client.get(reverse('mega_historial')).content.decode()
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)


class ListaTests(BaseMega):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.comida = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        cls.ropa = CategoriaMega.objects.create(nombre='Ropa', slug='ropa')
        cls.tienda_a, _ = crear_negocio('alfa')                       # completa, en el mega, comida
        cls.tienda_b, _ = crear_negocio('beta', horario=False)       # falta horario, ropa
        cls.tienda_c, _ = crear_negocio('gamma', producto=False, ubicacion=False)  # falta productos, sin ficha
        assert activacion.cambiar(cls.tienda_a, cls.superadmin, True, 'Piloto').ok
        FichaMega.objects.filter(empresa=cls.tienda_a).update(categoria=cls.comida)
        FichaMega.objects.filter(empresa=cls.tienda_b).update(categoria=cls.ropa)

    def slugs(self, **params):
        self.entrar()
        respuesta = self.client.get(reverse('mega_lista'), params)
        self.assertEqual(respuesta.status_code, 200)
        return {e.slug for e in respuesta.context['filas_empresas']} if 'filas_empresas' in respuesta.context else None

    def listado(self, **params):
        self.entrar()
        html = self.client.get(reverse('mega_lista'), params).content.decode()
        return {s for s in ('panaderia', 'alfa', 'beta', 'gamma') if f'data-empresa="{s}"' in html}

    def test_sin_filtros_lista_todos_los_negocios(self):
        self.assertEqual(self.listado(), {'panaderia', 'alfa', 'beta', 'gamma'})

    def test_buscador_por_nombre_o_slug(self):
        self.assertEqual(self.listado(q='alf'), {'alfa'})
        self.assertEqual(self.listado(q='  BETA '), {'beta'})
        self.assertEqual(self.listado(q='Gamma'), {'gamma'})  # por nombre ("Gamma")
        self.assertEqual(self.listado(q='no-existe'), set())

    def test_filtro_por_estado_mega(self):
        self.assertEqual(self.listado(estado='activo'), {'alfa'})
        self.assertEqual(self.listado(estado='inactivo'), {'panaderia', 'beta', 'gamma'})

    def test_filtro_por_categoria(self):
        self.assertEqual(self.listado(categoria=str(self.comida.pk)), {'alfa'})
        self.assertEqual(self.listado(categoria=str(self.ropa.pk)), {'beta'})
        self.assertEqual(self.listado(categoria='sin'), {'panaderia', 'gamma'})
        self.assertEqual(self.listado(categoria='abc'), {'panaderia', 'alfa', 'beta', 'gamma'})  # valor raro: se ignora

    def test_filtro_con_faltantes(self):
        self.assertEqual(self.listado(faltantes='1'), {'beta', 'gamma'})
        self.assertEqual(self.listado(faltantes='0'), {'panaderia', 'alfa'})

    def test_filtros_se_combinan(self):
        self.assertEqual(self.listado(q='a', faltantes='1', categoria=str(self.ropa.pk)), {'beta'})
        self.assertEqual(self.listado(estado='activo', faltantes='1'), set())

    def test_las_filas_indican_estado_categoria_y_faltantes(self):
        self.entrar()
        html = self.client.get(reverse('mega_lista')).content.decode()
        self.assertIn('Comida', html)
        self.assertIn('Ropa', html)
        self.assertIn('Horario', html)
        self.assertIn('Productos', html)

    def test_la_lista_no_hace_una_consulta_por_negocio(self):
        self.entrar()
        self.client.get(reverse('mega_lista'))  # calienta cachés
        with CaptureQueriesContext(connection) as pocas:
            self.client.get(reverse('mega_lista'))
        for i in range(6):
            crear_negocio(f'extra{i}')
        with CaptureQueriesContext(connection) as muchas:
            self.client.get(reverse('mega_lista'))
        self.assertEqual(len(muchas), len(pocas))

    def test_aviso_de_directorio_apagado(self):
        self.entrar()
        self.assertContains(self.client.get(reverse('mega_lista')), 'piloto cerrado')
        self.assertFalse(AjustesMega.objects.exists())  # mirar no escribe

    def test_enlaza_a_las_categorias_del_panel_generico(self):
        self.entrar()
        html = self.client.get(reverse('mega_lista')).content.decode()
        destino = reverse('saas_listar_registros', args=['megasistema', 'categoriamega'])
        self.assertIn(destino, html)
        self.assertEqual(self.client.get(destino).status_code, 200)
        self.assertEqual(self.client.get(reverse('saas_crear_registro', args=['megasistema', 'categoriamega'])).status_code, 200)

    def test_no_muestra_datos_personales_del_dueno(self):
        self.dueno.email = 'dueno-privado@example.com'
        self.dueno.save()
        self.entrar()
        for url in (reverse('mega_lista'), reverse('mega_ficha', args=[self.empresa.pk]), reverse('mega_historial')):
            html = self.client.get(url).content.decode()
            self.assertNotIn('dueno-privado@example.com', html)


class FichaTests(BaseMega):
    def test_ficha_lista_los_faltantes_y_el_historial_solo_de_ese_negocio(self):
        vacia, _ = crear_negocio('vacia', horario=False, producto=False)
        activacion.cambiar(self.empresa, self.superadmin, True, 'Motivo de panaderia')
        otra, _ = crear_negocio('otra')
        activacion.cambiar(otra, self.superadmin, True, 'Motivo de otra')
        self.entrar()
        pagina = self.client.get(reverse('mega_ficha', args=[vacia.pk]))
        self.assertContains(pagina, 'Falta confirmar el horario de atención')
        self.assertContains(pagina, 'Falta al menos un producto disponible con existencias')
        self.assertNotContains(pagina, 'Motivo de panaderia')
        self.assertNotContains(pagina, 'Motivo de otra')
        pagina = self.client.get(reverse('mega_ficha', args=[self.empresa.pk]))
        self.assertContains(pagina, 'Motivo de panaderia')
        self.assertNotContains(pagina, 'Motivo de otra')
        self.assertNotContains(pagina, 'Falta confirmar el horario')

    def test_asignar_categoria_no_toca_el_estado_ni_el_historial(self):
        categoria = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        self.entrar()
        respuesta = self.client.post(reverse('mega_ficha_categoria', args=[self.empresa.pk]),
                                     {'categoria': categoria.pk})
        self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]))
        ficha = FichaMega.objects.get(empresa=self.empresa)
        self.assertEqual(ficha.categoria, categoria)
        self.assertFalse(ficha.activo)
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_categoria_inactiva_o_inexistente_se_rechaza(self):
        self.sin_ficha()
        inactiva = CategoriaMega.objects.create(nombre='Vieja', slug='vieja', activa=False)
        self.entrar()
        for valor in (inactiva.pk, 9999, 'abc'):
            respuesta = self.client.post(reverse('mega_ficha_categoria', args=[self.empresa.pk]), {'categoria': valor})
            self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]),
                                 fetch_redirect_response=False)
            self.assertIn('Elige una categoría válida.', self.mensajes(self.client.get(respuesta['Location'])))
            self.assertFalse(FichaMega.objects.filter(empresa=self.empresa).exists())

    def test_categoria_solo_por_post(self):
        self.entrar()
        self.assertEqual(self.client.get(reverse('mega_ficha_categoria', args=[self.empresa.pk])).status_code, 405)


class HistorialTests(BaseMega):
    def test_historial_global_lista_todos_los_negocios_con_quien_cuando_motivo_y_plan(self):
        otra, _ = crear_negocio('otra')
        activacion.cambiar(self.empresa, self.superadmin, True, 'Primer motivo')
        activacion.cambiar(otra, self.superadmin, True, 'Segundo motivo')
        activacion.cambiar(otra, self.superadmin, False, 'Tercer motivo')
        self.entrar()
        pagina = self.client.get(reverse('mega_historial'))
        for texto in ('Primer motivo', 'Segundo motivo', 'Tercer motivo', 'Panaderia', 'Otra', 'super',
                      self.empresa.suscripcion.plan.nombre):
            self.assertContains(pagina, texto)
        # lo más reciente primero
        html = pagina.content.decode()
        self.assertLess(html.index('Tercer motivo'), html.index('Primer motivo'))

    def test_historial_conserva_el_nombre_si_se_borra_la_empresa(self):
        efimera, _ = crear_negocio('efimera')
        activacion.cambiar(efimera, self.superadmin, True, 'Piloto')
        efimera.delete()
        self.entrar()
        self.assertContains(self.client.get(reverse('mega_historial')), 'efimera')


class MenuTests(BaseMega):
    def test_el_menu_del_superadmin_tiene_una_sola_entrada_mega_sistema(self):
        self.entrar()
        html = self.client.get(reverse('dashboard_saas')).content.decode()
        self.assertEqual(html.count('href="%s"' % reverse('mega_lista')), 1)
        self.assertEqual(html.count('<span>Mega sistema</span>'), 1)

    def test_el_dueno_no_ve_la_entrada(self):
        self.entrar(self.dueno)
        html = self.client.get(reverse('dashboard_router'), follow=True).content.decode()
        self.assertNotIn(reverse('mega_lista'), html)
        self.assertNotIn('Mega sistema', html)

    def test_las_pantallas_marcan_la_entrada_y_abren_el_grupo(self):
        from dashboard.templatetags.menu_lateral import calcular_menu_activo
        for nombre in ('mega_lista', 'mega_ficha', 'mega_activar', 'mega_desactivar',
                       'mega_historial', 'mega_ficha_categoria'):
            self.assertEqual(calcular_menu_activo(nombre)['grupo'], 'saas', nombre)
            self.assertEqual(calcular_menu_activo(nombre)['opcion'], 'mega_lista', nombre)
        self.assertTrue(calcular_menu_activo('mega_lista')['exacta'])
        self.assertFalse(calcular_menu_activo('mega_ficha')['exacta'])
        self.entrar()
        html = self.client.get(reverse('mega_lista')).content.decode()
        self.assertRegex(html, r'href="%s"[^>]*aria-current="page"' % re.escape(reverse('mega_lista')))


class TextosEnEspanolTests(BaseMega):
    def test_las_pantallas_estan_en_espanol(self):
        self.entrar()
        lista = self.client.get(reverse('mega_lista')).content.decode()
        ficha = self.client.get(reverse('mega_ficha', args=[self.empresa.pk])).content.decode()
        historial = self.client.get(reverse('mega_historial')).content.decode()
        self.assertIn('Mega sistema', lista)
        self.assertIn('Motivo', ficha)
        self.assertIn('Historial', historial)
        for html in (lista, ficha, historial):
            self.assertIn('<html lang="es"', html.replace("lang='es'", 'lang="es"'))
            for ingles in ('Activate', 'Deactivate', 'Reason', 'History', 'Search'):
                self.assertNotIn(f'>{ingles}<', html)


class EscrituraSoloPorElServicioTests(BaseMega):
    """FichaMega.activo y CambioMega solo se escriben desde activacion.cambiar (aunque el llamador quiera otra cosa)."""

    def datos_cambio(self, **extra):
        datos = dict(empresa=self.empresa, empresa_nombre='Panaderia', empresa_slug='panaderia',
                     usuario=self.superadmin, usuario_nombre='super', accion='activar', motivo='Falso')
        datos.update(extra)
        return datos

    def activa(self, empresa=None):
        return FichaMega.objects.filter(empresa=empresa or self.empresa, activo=True).exists()

    # --- FichaMega.activo ---
    def test_ficha_nueva_activa_fuera_del_servicio_se_rechaza(self):
        self.sin_ficha()
        with self.assertRaises(ValueError):
            FichaMega.objects.create(empresa=self.empresa, activo=True)
        with self.assertRaises(ValueError):
            FichaMega(empresa=self.empresa, activo=True).save()
        self.assertEqual(FichaMega.objects.count(), 0)

    def test_ficha_nueva_inactiva_si_se_puede_crear(self):
        self.sin_ficha()
        self.assertFalse(FichaMega.objects.create(empresa=self.empresa).activo)

    def test_cambiar_activo_de_una_ficha_existente_fuera_del_servicio_se_rechaza(self):
        ficha = FichaMega.objects.get(empresa=self.empresa)  # `crear_negocio` ya la dejó, con ubicación
        ficha.activo = True
        for kwargs in ({}, {'update_fields': ['activo']}):
            with self.assertRaises(ValueError):
                ficha.save(**kwargs)
        self.assertFalse(self.activa())
        # y al revés: desactivar una activa tampoco
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        ficha = FichaMega.objects.get(empresa=self.empresa)
        ficha.activo = False
        with self.assertRaises(ValueError):
            ficha.save()
        self.assertTrue(self.activa())

    def test_guardar_otros_campos_de_la_ficha_si_se_puede(self):
        categoria = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        ficha = FichaMega.objects.get(empresa=self.empresa)
        ficha.categoria = categoria
        ficha.descripcion_corta = 'Pan fresco'
        ficha.save()
        ficha.refresh_from_db()
        self.assertEqual((ficha.categoria, ficha.descripcion_corta, ficha.activo), (categoria, 'Pan fresco', True))

    def test_update_y_bulk_masivos_no_pueden_tocar_activo(self):
        self.sin_ficha()
        ficha = FichaMega.objects.create(empresa=self.empresa)
        with self.assertRaises(ValueError):
            FichaMega.objects.filter(pk=ficha.pk).update(activo=True)
        with self.assertRaises(ValueError):
            FichaMega.objects.bulk_create([FichaMega(empresa=crear_negocio('otra')[0], activo=True)])
        ficha.activo = True
        with self.assertRaises(ValueError):
            FichaMega.objects.bulk_update([ficha], ['activo'])
        self.assertFalse(FichaMega.objects.filter(activo=True).exists())
        # otros campos por update masivo siguen permitidos
        self.assertEqual(FichaMega.objects.filter(pk=ficha.pk).update(descripcion_corta='Hola'), 1)

    def test_el_servicio_sigue_activando_y_desactivando(self):
        self.assertTrue(activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto').ok)
        self.assertTrue(self.activa())
        self.assertTrue(activacion.cambiar(self.empresa, self.superadmin, False, 'Fuera').ok)
        self.assertFalse(self.activa())

    def test_la_autorizacion_no_se_queda_abierta_despues_del_servicio(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        ficha = FichaMega.objects.get(empresa=self.empresa)
        ficha.activo = False
        with self.assertRaises(ValueError):
            ficha.save()
        # tampoco tras un intento bloqueado por faltantes
        vacia, _ = crear_negocio('vacia3', horario=False)
        activacion.cambiar(vacia, self.superadmin, True, 'Piloto')
        with self.assertRaises(ValueError):
            FichaMega.objects.create(empresa=vacia, activo=True)

    # --- CambioMega ---
    def test_cambio_no_se_crea_fuera_del_servicio(self):
        with self.assertRaises(ValueError):
            CambioMega.objects.create(**self.datos_cambio())
        with self.assertRaises(ValueError):
            CambioMega(**self.datos_cambio()).save()
        with self.assertRaises(ValueError):
            CambioMega.objects.bulk_create([CambioMega(**self.datos_cambio())])
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_cambio_no_se_edita_ni_borra_en_masa(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        with self.assertRaises(ValueError):
            CambioMega.objects.all().delete()
        with self.assertRaises(ValueError):
            CambioMega.objects.update(motivo='Reescrito')
        with self.assertRaises(ValueError):
            CambioMega.objects.filter(accion='activar').update(motivo='Reescrito')
        cambio = CambioMega.objects.get()
        cambio.motivo = 'Reescrito'
        with self.assertRaises(ValueError):
            CambioMega.objects.bulk_update([cambio], ['motivo'])
        with self.assertRaises(ValueError):
            CambioMega.objects.filter(pk=cambio.pk).delete()
        self.assertEqual(list(CambioMega.objects.values_list('motivo', flat=True)), ['Piloto'])

    def test_borrar_empresa_o_usuario_no_choca_con_el_bloqueo(self):
        empresa, _ = crear_negocio('efimera2')
        otro = User.objects.create_user('otro_super', password=CLAVE)
        activacion.cambiar(empresa, otro, True, 'Piloto')
        empresa.delete()
        otro.delete()
        cambio = CambioMega.objects.get()
        self.assertEqual((cambio.empresa, cambio.usuario, cambio.motivo), (None, None, 'Piloto'))

    # --- panel genérico saas/control-panel (dashboard/views.py, sin tocarlo) ---
    def url(self, nombre, modelo, *extra):
        return reverse(nombre, args=['megasistema', modelo, *extra])

    def test_panel_generico_no_activa_una_ficha(self):
        self.sin_ficha()
        ficha = FichaMega.objects.create(empresa=self.empresa)
        self.entrar()
        url = self.url('saas_editar_registro', 'fichamega', ficha.pk)
        self.assertEqual(self.client.get(url).status_code, 200)
        respuesta = self.client.post(url, {'empresa': self.empresa.pk, 'activo': 'on', 'descripcion_corta': ''})
        self.assertEqual(respuesta.status_code, 200)  # vuelve al formulario con el error; no redirige como éxito
        self.assertFalse(self.activa())
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_panel_generico_no_crea_una_ficha_activa(self):
        self.sin_ficha()
        self.entrar()
        respuesta = self.client.post(self.url('saas_crear_registro', 'fichamega'),
                                     {'empresa': self.empresa.pk, 'activo': 'on', 'descripcion_corta': ''})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(FichaMega.objects.count(), 0)

    def test_panel_generico_no_desactiva_una_ficha_activa(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        ficha = FichaMega.objects.get(empresa=self.empresa)
        self.entrar()
        respuesta = self.client.post(self.url('saas_editar_registro', 'fichamega', ficha.pk),
                                     {'empresa': self.empresa.pk, 'descripcion_corta': ''})  # activo sin marcar
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(self.activa())

    def test_panel_generico_no_crea_edita_ni_borra_cambios(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        cambio = CambioMega.objects.get()
        self.entrar()
        datos = {'empresa': self.empresa.pk, 'empresa_nombre': 'Falso', 'empresa_slug': 'falso',
                 'usuario': self.superadmin.pk, 'usuario_nombre': 'x', 'accion': 'activar',
                 'motivo': 'Inventado', 'plan_nombre': 'x'}
        self.assertEqual(self.client.post(self.url('saas_crear_registro', 'cambiomega'), datos).status_code, 200)
        self.assertEqual(self.client.post(self.url('saas_editar_registro', 'cambiomega', cambio.pk),
                                          dict(datos, motivo='Reescrito')).status_code, 200)
        self.client.post(self.url('saas_eliminar_registro', 'cambiomega', cambio.pk))
        self.assertEqual(list(CambioMega.objects.values_list('motivo', flat=True)), ['Piloto'])

    def test_panel_generico_no_borra_una_ficha_activa(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        ficha = FichaMega.objects.get(empresa=self.empresa)
        self.entrar()
        self.client.post(self.url('saas_eliminar_registro', 'fichamega', ficha.pk))
        self.assertTrue(self.activa())
        self.assertEqual(CambioMega.objects.count(), 1)

    def test_ficha_activa_no_se_borra_fuera_del_servicio_pero_la_inactiva_si(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        ficha = FichaMega.objects.get(empresa=self.empresa)
        with self.assertRaises(ValueError):
            ficha.delete()
        with self.assertRaises(ValueError):
            FichaMega.objects.filter(pk=ficha.pk).delete()
        self.assertTrue(self.activa())
        activacion.cambiar(self.empresa, self.superadmin, False, 'Fuera')
        FichaMega.objects.get(empresa=self.empresa).delete()
        self.assertFalse(FichaMega.objects.exists())

    def test_borrar_la_empresa_borra_su_ficha_activa_sin_error(self):
        empresa, _ = crear_negocio('adios')
        activacion.cambiar(empresa, self.superadmin, True, 'Piloto')
        empresa.delete()
        self.assertFalse(FichaMega.objects.filter(activo=True).exists())


class RobustezTests(BaseMega):
    """Hallazgos de la verificación independiente (T2)."""

    def test_la_bandera_del_servicio_se_apaga_si_hay_una_excepcion(self):
        from .models import _autorizado
        with self.assertRaises(RuntimeError):
            with escritura_del_servicio():
                raise RuntimeError
        self.assertFalse(_autorizado())

    def test_categoria_con_digito_unicode_no_da_500(self):
        self.entrar()
        self.assertEqual(self.client.get(reverse('mega_lista'), {'categoria': '²'}).status_code, 200)
        respuesta = self.client.post(reverse('mega_ficha_categoria', args=[self.empresa.pk]), {'categoria': '²'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(FichaMega.objects.filter(empresa=self.empresa, categoria__isnull=False).exists())


class CarrerasTests(BaseMega):
    """T3 (S6): doble POST en una ficha nueva y guardar_categoria nunca duplican ni dan 500."""

    MENSAJE_ACTIVAR = ('Otro cambio simultáneo en este negocio impidió completar la operación. '
                       'Revisa el historial e inténtalo de nuevo.')
    MENSAJE_CATEGORIA = 'No se pudo guardar la categoría porque otro cambio se hizo al mismo tiempo. Inténtalo de nuevo.'

    def rival_activa(self, empresa):
        """Lo que habría dejado el otro POST ya confirmado: ficha activa y su CambioMega."""
        with escritura_del_servicio():
            FichaMega.objects.create(empresa=empresa, activo=True)
            CambioMega.objects.create(
                empresa=empresa, empresa_nombre=empresa.nombre, empresa_slug=empresa.slug,
                usuario=self.superadmin, usuario_nombre='super', accion='activar', motivo='Rival')

    def carrera(self, empresa, rival=True, integridad=False):
        """Parche de get_or_create: el otro POST se confirma justo cuando este busca/crea la ficha.

        Con `integridad`, además, la creación choca con la unicidad (IntegrityError); en ese caso el rival ya
        estaba confirmado antes de empezar, porque el savepoint del choque descartaría lo que escribiera después.
        """
        if rival and integridad:
            self.rival_activa(empresa)
            rival = False
        original = FichaMega.objects.get_or_create
        pendiente = [True]

        def lado(*args, **kwargs):
            if pendiente[0]:
                pendiente[0] = False
                if rival:
                    self.rival_activa(empresa)
                if integridad:
                    raise IntegrityError('duplicate key value violates unique constraint')
            return original(*args, **kwargs)
        return mock.patch.object(FichaMega.objects, 'get_or_create', side_effect=lado)

    def test_ficha_nueva_con_rival_ya_confirmado_deja_un_solo_cambio(self):
        self.sin_ficha()
        with self.carrera(self.empresa):
            resultado = activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.assertFalse(resultado.ok)
        self.assertEqual(resultado.mensaje, 'El negocio ya está activo en el mega sistema.')
        self.assertEqual(list(CambioMega.objects.values_list('motivo', flat=True)), ['Rival'])
        self.assertTrue(FichaMega.objects.get(empresa=self.empresa).activo)

    def test_choque_de_unicidad_al_crear_la_ficha_no_duplica_ni_revienta(self):
        self.sin_ficha()
        with self.carrera(self.empresa, integridad=True):
            resultado = activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.assertFalse(resultado.ok)
        self.assertEqual(resultado.mensaje, 'El negocio ya está activo en el mega sistema.')
        self.assertEqual(CambioMega.objects.count(), 1)

    def test_choque_sin_ficha_visible_devuelve_mensaje_claro_y_no_registra(self):
        self.sin_ficha()
        with self.carrera(self.empresa, rival=False, integridad=True):
            resultado = activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto')
        self.assertFalse(resultado.ok)
        self.assertEqual(resultado.mensaje, self.MENSAJE_ACTIVAR)
        self.assertEqual(CambioMega.objects.count(), 0)
        self.assertFalse(FichaMega.objects.filter(empresa=self.empresa).exists())

    def test_doble_post_por_vista_registra_un_solo_cambio_y_responde_302(self):
        self.sin_ficha()
        self.entrar()
        with self.carrera(self.empresa, integridad=True):
            respuesta = self.pedir('mega_activar', self.empresa.pk, motivo='Piloto')
        self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(CambioMega.objects.count(), 1)
        self.assertIn('El negocio ya está activo en el mega sistema.',
                      self.mensajes(self.client.get(respuesta['Location'])))

    def test_choque_por_vista_sin_ficha_muestra_el_toast_claro(self):
        self.sin_ficha()
        self.entrar()
        with self.carrera(self.empresa, rival=False, integridad=True):
            respuesta = self.pedir('mega_activar', self.empresa.pk, motivo='Piloto')
        self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]),
                             fetch_redirect_response=False)
        self.assertIn(self.MENSAJE_ACTIVAR, self.mensajes(self.client.get(respuesta['Location'])))
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_un_intento_bloqueado_no_deja_ficha_vacia(self):
        empresa, _ = crear_negocio('bloqueada', horario=False, ubicacion=False)
        resultado = activacion.cambiar(empresa, self.superadmin, True, 'Piloto')
        self.assertFalse(resultado.ok)
        self.assertFalse(FichaMega.objects.filter(empresa=empresa).exists())
        self.assertEqual(CambioMega.objects.count(), 0)

    def test_un_intento_bloqueado_conserva_la_categoria_de_una_ficha_existente(self):
        self.sin_ficha()
        categoria = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        FichaMega.objects.create(empresa=self.empresa, categoria=categoria)
        AjustesTienda.objects.filter(empresa=self.empresa).update(horario_confirmado_en=None)
        self.assertFalse(activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto').ok)
        self.assertEqual(FichaMega.objects.get(empresa=self.empresa).categoria, categoria)

    def test_guardar_categoria_con_choque_en_ficha_nueva_responde_302_con_mensaje(self):
        self.sin_ficha()
        categoria = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        self.entrar()
        with mock.patch.object(FichaMega, 'save', side_effect=IntegrityError('duplicate key')):
            respuesta = self.client.post(reverse('mega_ficha_categoria', args=[self.empresa.pk]),
                                         {'categoria': categoria.pk})
        self.assertRedirects(respuesta, reverse('mega_ficha', args=[self.empresa.pk]),
                             fetch_redirect_response=False)
        self.assertIn(self.MENSAJE_CATEGORIA, self.mensajes(self.client.get(respuesta['Location'])))
        self.assertFalse(FichaMega.objects.filter(empresa=self.empresa).exists())

    def test_guardar_categoria_con_choque_en_ficha_existente_responde_302_con_mensaje(self):
        self.sin_ficha()
        categoria = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        FichaMega.objects.create(empresa=self.empresa)
        self.entrar()
        with mock.patch.object(FichaMega, 'save', side_effect=IntegrityError('fk')):
            respuesta = self.client.post(reverse('mega_ficha_categoria', args=[self.empresa.pk]),
                                         {'categoria': categoria.pk})
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(self.MENSAJE_CATEGORIA, self.mensajes(self.client.get(respuesta['Location'])))
        self.assertIsNone(FichaMega.objects.get(empresa=self.empresa).categoria)

    def test_guardar_categoria_ficha_creada_por_otro_en_el_mismo_instante(self):
        self.sin_ficha()
        categoria = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        self.entrar()
        original = FichaMega.objects.get_or_create
        veces = []

        def lado(*args, **kwargs):
            if not veces:
                veces.append(1)
                FichaMega.objects.create(empresa=self.empresa)  # el otro POST ya la creó
            return original(*args, **kwargs)
        with mock.patch.object(FichaMega.objects, 'get_or_create', side_effect=lado):
            respuesta = self.client.post(reverse('mega_ficha_categoria', args=[self.empresa.pk]),
                                         {'categoria': categoria.pk})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(FichaMega.objects.filter(empresa=self.empresa).count(), 1)
        self.assertEqual(FichaMega.objects.get(empresa=self.empresa).categoria, categoria)

    def test_guardar_categoria_sigue_funcionando_sin_choque(self):
        categoria = CategoriaMega.objects.create(nombre='Comida', slug='comida')
        self.entrar()
        ruta = reverse('mega_ficha_categoria', args=[self.empresa.pk])
        respuesta = self.client.post(ruta, {'categoria': categoria.pk})
        self.assertIn('Categoría guardada.', self.mensajes(self.client.get(respuesta['Location'])))
        self.assertEqual(FichaMega.objects.get(empresa=self.empresa).categoria, categoria)
        self.client.post(ruta, {'categoria': ''})  # quitar la categoría
        self.assertIsNone(FichaMega.objects.get(empresa=self.empresa).categoria)
        self.assertEqual(CambioMega.objects.count(), 0)
