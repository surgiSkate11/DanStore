"""Cuentas bancarias del negocio (3.11.0, S5 y S9): modelo, ayudante de consulta y gestión del dueño."""
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from empresas.models import CuentaBancaria
from empresas.testing import crear_empresa_con_dueno
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile

CLAVE = 'Clave-prueba-123'


def _cuenta(empresa, **cambios):
    datos = dict(banco='Banco Pichincha', tipo='ahorros', numero='2200123456',
                 titular='Panadería Don Luis', activa=True)
    datos.update(cambios)
    return CuentaBancaria.objects.create(empresa=empresa, **datos)


def _datos(**cambios):
    datos = {'banco': 'Banco Guayaquil', 'tipo': 'corriente', 'numero': '0012345678',
             'titular': 'Tienda Ana', 'activa': 'on'}
    datos.update(cambios)
    return {k: v for k, v in datos.items() if v is not None}


class CuentasBase(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('panaderia')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('tienda-b')
        self.client.login(username='dueno_panaderia', password=CLAVE)
        self.url = reverse('cuentas_bancarias')

    def url_de(self, nombre, cuenta):
        return reverse(nombre, args=[cuenta.pk])


class ModeloTests(TestCase):
    def setUp(self):
        self.empresa, _ = crear_empresa_con_dueno('panaderia')
        self.otra, _ = crear_empresa_con_dueno('tienda-b')

    def test_tipo_tiene_opciones_en_espanol(self):
        self.assertEqual(
            dict(CuentaBancaria.TIPOS),
            {'ahorros': 'Ahorros', 'corriente': 'Corriente'},
        )

    def test_activas_de_solo_devuelve_las_activas_de_esa_empresa(self):
        a = _cuenta(self.empresa, numero='1111111111')
        _cuenta(self.empresa, numero='2222222222', activa=False)
        _cuenta(self.otra, numero='3333333333')
        self.assertEqual(list(CuentaBancaria.activas_de(self.empresa)), [a])

    def test_activas_de_otra_empresa_no_incluye_las_de_la_primera(self):
        _cuenta(self.empresa)
        self.assertEqual(CuentaBancaria.activas_de(self.otra).count(), 0)

    def test_numero_con_letras_no_pasa_full_clean(self):
        cuenta = CuentaBancaria(empresa=self.empresa, banco='B', tipo='ahorros',
                                numero='12ab5678', titular='T')
        with self.assertRaises(ValidationError) as cm:
            cuenta.full_clean()
        self.assertIn('numero', cm.exception.message_dict)


class ListarYCrearTests(CuentasBase):
    def test_lista_solo_las_cuentas_de_mi_empresa(self):
        _cuenta(self.empresa, banco='Banco Mio')
        _cuenta(self.otra, banco='Banco Ajeno', numero='9999999999')
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Banco Mio')
        self.assertNotContains(r, 'Banco Ajeno')
        self.assertNotContains(r, '9999999999')

    def test_crear_guarda_la_cuenta_en_mi_empresa_y_avisa_en_espanol(self):
        r = self.client.post(self.url, _datos(), follow=True)
        cuenta = CuentaBancaria.objects.get()
        self.assertEqual(cuenta.empresa, self.empresa)
        self.assertEqual((cuenta.banco, cuenta.tipo, cuenta.numero, cuenta.titular, cuenta.activa),
                         ('Banco Guayaquil', 'corriente', '0012345678', 'Tienda Ana', True))
        self.assertRedirects(r, self.url)
        self.assertContains(r, 'Cuenta bancaria agregada.')

    def test_la_empresa_del_post_se_ignora(self):
        self.client.post(self.url, _datos(empresa=str(self.otra.pk)))
        self.assertEqual(CuentaBancaria.objects.get().empresa, self.empresa)
        self.assertEqual(CuentaBancaria.objects.filter(empresa=self.otra).count(), 0)

    def test_sin_marcar_activa_se_crea_inactiva(self):
        self.client.post(self.url, _datos(activa=None))
        self.assertFalse(CuentaBancaria.objects.get().activa)

    def test_la_pagina_trae_csrf_y_viewport_para_celular(self):
        _cuenta(self.empresa)
        r = self.client.get(self.url)
        self.assertContains(r, 'csrfmiddlewaretoken')
        self.assertContains(r, 'table-responsive')


class ValidacionTests(CuentasBase):
    def _rechaza(self, mensaje, **cambios):
        r = self.client.post(self.url, _datos(**cambios))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, mensaje)
        self.assertEqual(CuentaBancaria.objects.count(), 0)

    def test_numero_con_letras_o_simbolos_se_rechaza(self):
        self._rechaza('El número de cuenta solo puede tener dígitos.', numero='22-0012a')

    def test_numero_con_espacios_en_medio_se_rechaza(self):
        self._rechaza('El número de cuenta solo puede tener dígitos.', numero='2200 1234')

    def test_numero_muy_corto_se_rechaza(self):
        self._rechaza('El número de cuenta debe tener entre 6 y 20 dígitos.', numero='12345')

    def test_numero_muy_largo_se_rechaza(self):
        self._rechaza('El número de cuenta debe tener entre 6 y 20 dígitos.', numero='1' * 21)

    def test_banco_obligatorio(self):
        self._rechaza('Este campo es obligatorio.', banco='   ')

    def test_titular_obligatorio(self):
        self._rechaza('Este campo es obligatorio.', titular='')

    def test_tipo_invalido_se_rechaza(self):
        self._rechaza('Escoja una opción válida', tipo='plazo-fijo')

    def test_numero_con_espacios_a_los_lados_se_limpia(self):
        self.client.post(self.url, _datos(numero='  2200123456  '))
        self.assertEqual(CuentaBancaria.objects.get().numero, '2200123456')

    def test_editar_con_datos_invalidos_no_cambia_la_cuenta(self):
        c = _cuenta(self.empresa)
        r = self.client.post(self.url_de('cuenta_bancaria_editar', c), _datos(numero='abc'))
        self.assertEqual(r.status_code, 200)
        c.refresh_from_db()
        self.assertEqual(c.numero, '2200123456')


class EditarTests(CuentasBase):
    def test_get_muestra_el_formulario_con_los_datos_actuales(self):
        c = _cuenta(self.empresa, banco='Banco Pichincha')
        r = self.client.get(self.url_de('cuenta_bancaria_editar', c))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Banco Pichincha')
        self.assertContains(r, 'csrfmiddlewaretoken')

    def test_editar_cambia_los_campos_y_avisa(self):
        c = _cuenta(self.empresa)
        r = self.client.post(self.url_de('cuenta_bancaria_editar', c),
                             _datos(banco='Produbanco', numero='555666777', activa=None), follow=True)
        c.refresh_from_db()
        self.assertEqual((c.banco, c.numero, c.activa, c.empresa),
                         ('Produbanco', '555666777', False, self.empresa))
        self.assertRedirects(r, self.url)
        self.assertContains(r, 'Cuenta bancaria actualizada.')

    def test_editar_no_puede_mover_la_cuenta_a_otra_empresa(self):
        c = _cuenta(self.empresa)
        self.client.post(self.url_de('cuenta_bancaria_editar', c), _datos(empresa=str(self.otra.pk)))
        c.refresh_from_db()
        self.assertEqual(c.empresa, self.empresa)


class AlternarYEliminarTests(CuentasBase):
    def test_alternar_desactiva_y_vuelve_a_activar(self):
        c = _cuenta(self.empresa, activa=True)
        url = self.url_de('cuenta_bancaria_alternar', c)
        r = self.client.post(url, follow=True)
        c.refresh_from_db()
        self.assertFalse(c.activa)
        self.assertContains(r, 'Cuenta bancaria desactivada.')
        r = self.client.post(url, follow=True)
        c.refresh_from_db()
        self.assertTrue(c.activa)
        self.assertContains(r, 'Cuenta bancaria activada.')

    def test_eliminar_borra_la_cuenta_y_avisa(self):
        c = _cuenta(self.empresa)
        r = self.client.post(self.url_de('cuenta_bancaria_eliminar', c), follow=True)
        self.assertEqual(CuentaBancaria.objects.count(), 0)
        self.assertContains(r, 'Cuenta bancaria eliminada.')

    def test_alternar_y_eliminar_con_get_no_cambian_nada(self):
        c = _cuenta(self.empresa)
        for nombre in ('cuenta_bancaria_alternar', 'cuenta_bancaria_eliminar'):
            r = self.client.get(self.url_de(nombre, c))
            self.assertEqual(r.status_code, 405)
        c.refresh_from_db()
        self.assertTrue(c.activa)


class AislamientoTests(CuentasBase):
    """S9: la cuenta de otra empresa responde 404 y no cambia."""

    def setUp(self):
        super().setUp()
        self.ajena = _cuenta(self.otra, banco='Banco Ajeno', numero='9999999999', activa=True)

    def _intacta(self):
        self.ajena.refresh_from_db()
        self.assertEqual((self.ajena.banco, self.ajena.numero, self.ajena.activa, self.ajena.empresa),
                         ('Banco Ajeno', '9999999999', True, self.otra))

    def test_editar_get_de_cuenta_ajena_da_404(self):
        self.assertEqual(self.client.get(self.url_de('cuenta_bancaria_editar', self.ajena)).status_code, 404)

    def test_editar_post_de_cuenta_ajena_da_404_y_no_cambia(self):
        r = self.client.post(self.url_de('cuenta_bancaria_editar', self.ajena), _datos(banco='Robada'))
        self.assertEqual(r.status_code, 404)
        self._intacta()

    def test_alternar_cuenta_ajena_da_404_y_no_cambia(self):
        r = self.client.post(self.url_de('cuenta_bancaria_alternar', self.ajena))
        self.assertEqual(r.status_code, 404)
        self._intacta()

    def test_eliminar_cuenta_ajena_da_404_y_no_borra(self):
        r = self.client.post(self.url_de('cuenta_bancaria_eliminar', self.ajena))
        self.assertEqual(r.status_code, 404)
        self.assertTrue(CuentaBancaria.objects.filter(pk=self.ajena.pk).exists())
        self._intacta()

    def test_superadmin_va_a_su_panel_saas(self):
        User.objects.create_superuser('root', 'root@example.com', CLAVE)
        self.client.logout()
        self.client.login(username='root', password=CLAVE)
        self.assertRedirects(self.client.get(self.url), reverse('dashboard_saas'), fetch_redirect_response=False)
        self.assertRedirects(self.client.post(self.url, _datos()), reverse('dashboard_saas'), fetch_redirect_response=False)
        self.assertEqual(CuentaBancaria.objects.filter(empresa=self.empresa).count(), 0)


class PermisosTests(CuentasBase):
    def _empleado(self, permisos, modulo='tienda'):
        mod, _ = ModuloSaaS.objects.get_or_create(codigo=modulo, defaults={'nombre': modulo})
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre='Cajero', permisos_detallados=permisos)
        cargo.modulos_permitidos.add(mod)
        user = User.objects.create_user(username='empleado1', password=CLAVE)
        UserProfile.objects.update_or_create(
            user=user, defaults={'empresa': self.empresa, 'rol': 'employee', 'cargo': cargo})
        self.client.logout()
        self.client.login(username='empleado1', password=CLAVE)

    def test_anonimo_es_enviado_al_login(self):
        self.client.logout()
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r.url)

    def test_empleado_sin_permiso_editar_no_puede_ver_ni_crear(self):
        self._empleado({'tienda': ['ver']})
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, _datos()).status_code, 403)
        self.assertEqual(CuentaBancaria.objects.count(), 0)

    def test_empleado_sin_permiso_editar_no_puede_editar_alternar_ni_eliminar(self):
        self._empleado({'tienda': ['ver']})
        c = _cuenta(self.empresa)
        self.assertEqual(self.client.post(self.url_de('cuenta_bancaria_editar', c), _datos(banco='X')).status_code, 403)
        self.assertEqual(self.client.post(self.url_de('cuenta_bancaria_alternar', c)).status_code, 403)
        self.assertEqual(self.client.post(self.url_de('cuenta_bancaria_eliminar', c)).status_code, 403)
        c.refresh_from_db()
        self.assertEqual((c.banco, c.activa), ('Banco Pichincha', True))

    def test_empleado_sin_el_modulo_tienda_recibe_403(self):
        self._empleado({'ventas': ['ver', 'editar']}, modulo='ventas')
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_empleado_con_permiso_editar_en_tienda_puede_crear(self):
        self._empleado({'tienda': ['ver', 'editar']})
        r = self.client.post(self.url, _datos())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CuentaBancaria.objects.get().empresa, self.empresa)


class ConfiguracionTiendaTests(CuentasBase):
    """Pulido T1: el editor visual sigue guardando colores, pero ya no maneja contacto ni cuentas."""

    def test_guardar_configuracion_tienda_sigue_funcionando(self):
        r = self.client.post(reverse('configuracion_tienda'), {
            'nombre_empresa': 'Panadería Nueva', 'telefono_whatsapp': '593991234567',
            'color_primario': '#112233',
        }, follow=True)
        self.empresa.refresh_from_db()
        # Cambia: el color. No cambian (viven en Perfil y en «Datos de la tienda»): nombre y WhatsApp.
        self.assertEqual(self.empresa.color_primario, '#112233')
        self.assertNotEqual(self.empresa.nombre, 'Panadería Nueva')
        self.assertEqual(self.empresa.telefono_whatsapp, '')
        self.assertContains(r, 'Configuración de la tienda actualizada con éxito.')

    def test_el_editor_ya_no_trae_las_cuentas_bancarias(self):
        r = self.client.get(reverse('configuracion_tienda'))
        self.assertNotContains(r, 'Administrar cuentas bancarias')
        self.assertNotContains(r, 'Cuentas bancarias')
