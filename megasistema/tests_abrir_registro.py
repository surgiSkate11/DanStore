"""Mega sistema T10 / F8 (S11): el superadmin abre o cierra el registro de compradores con motivo y registro.

Mismo mecanismo que el directorio (`tests_abrir_directorio`): solo POST, solo superadmin, motivo obligatorio y un
`CambioMega` por cada cambio. Arranca cerrado.
"""
from django.test import Client
from django.urls import reverse

from . import activacion
from .models import AjustesMega, CambioMega
from .tests import BaseMega

ACCIONES = ('abrir_registro', 'cerrar_registro')


def abierto():
    return AjustesMega.objects.filter(registro_abierto=True).exists()


class RegistroBase(BaseMega):
    def pedir(self, accion='abrir', motivo='Piloto con dos negocios', cliente=None, **extra):
        datos = {'accion': accion, 'motivo': motivo}
        datos.update(extra)
        return (cliente or self.client).post(reverse('mega_registro'), datos)

    def registros(self):
        return list(CambioMega.objects.filter(accion__in=ACCIONES))


class AccesoRegistroTests(RegistroBase):
    def test_la_ruta_vive_bajo_saas_mega_y_arranca_cerrado(self):
        self.assertEqual(reverse('mega_registro'), '/saas/mega/registro/')
        self.assertFalse(abierto())
        self.assertFalse(AjustesMega.registro_comprador_abierto())

    def test_anonimo_va_al_login_y_no_cambia_nada(self):
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('login', respuesta['Location'])
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])

    def test_dueno_y_empleado_reciben_403_y_no_cambian_nada(self):
        for usuario in (self.dueno, self.empleado):
            self.client.force_login(usuario)
            self.assertEqual(self.pedir().status_code, 403)
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])

    def test_get_responde_405_y_sin_token_csrf_se_rechaza(self):
        self.entrar()
        self.assertEqual(self.client.get(reverse('mega_registro')).status_code, 405)
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.superadmin)
        self.assertEqual(self.pedir(cliente=cliente).status_code, 403)
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])


class CambiarRegistroTests(RegistroBase):
    def test_abrir_cambia_el_interruptor_y_registra_quien_cuando_y_motivo(self):
        self.entrar()
        respuesta = self.pedir('abrir', '  Piloto con dos negocios  ')
        self.assertRedirects(respuesta, reverse('mega_lista'))
        self.assertTrue(AjustesMega.registro_comprador_abierto())
        (cambio,) = self.registros()
        self.assertEqual((cambio.accion, cambio.motivo, cambio.usuario, cambio.usuario_nombre),
                         ('abrir_registro', 'Piloto con dos negocios', self.superadmin, 'super'))
        self.assertIsNone(cambio.empresa)
        self.assertEqual(cambio.empresa_nombre, CambioMega.NOMBRE_DEL_REGISTRO)

    def test_cerrar_vuelve_a_cerrarlo_y_deja_los_dos_registros(self):
        self.entrar()
        self.pedir('abrir', 'Abrimos')
        self.pedir('cerrar', 'Hubo abuso')
        self.assertFalse(abierto())
        self.assertEqual([(c.accion, c.motivo) for c in reversed(self.registros())],
                         [('abrir_registro', 'Abrimos'), ('cerrar_registro', 'Hubo abuso')])

    def test_sin_motivo_o_con_accion_desconocida_no_cambia_nada(self):
        self.entrar()
        for motivo in ('', '   '):
            respuesta = self.client.post(reverse('mega_registro'), {'accion': 'abrir', 'motivo': motivo}, follow=True)
            self.assertIn(activacion.MENSAJE_SIN_MOTIVO, self.mensajes(respuesta))
        for accion in ('', 'borrar', 'ABRIR'):
            self.assertEqual(self.pedir(accion=accion).status_code, 302)
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])
        self.assertFalse(AjustesMega.objects.exists())

    def test_toasts_y_repetir_el_estado_no_registra(self):
        self.entrar()
        respuesta = self.client.post(reverse('mega_registro'), {'accion': 'cerrar', 'motivo': 'Otra vez'}, follow=True)
        self.assertIn(activacion.MENSAJE_REGISTRO_YA_CERRADO, self.mensajes(respuesta))
        respuesta = self.client.post(reverse('mega_registro'), {'accion': 'abrir', 'motivo': 'Listo'}, follow=True)
        self.assertIn('Registro de compradores abierto.', self.mensajes(respuesta))
        respuesta = self.client.post(reverse('mega_registro'), {'accion': 'abrir', 'motivo': 'Segunda'}, follow=True)
        self.assertIn(activacion.MENSAJE_REGISTRO_YA_ABIERTO, self.mensajes(respuesta))
        self.assertEqual([c.motivo for c in self.registros()], ['Listo'])

    def test_no_toca_el_directorio_ni_al_reves(self):
        self.entrar()
        self.pedir('abrir', 'Registro')
        self.assertFalse(AjustesMega.directorio_publico())
        self.client.post(reverse('mega_directorio'), {'accion': 'abrir', 'motivo': 'Directorio'})
        self.client.post(reverse('mega_registro'), {'accion': 'cerrar', 'motivo': 'Cerrar registro'})
        self.assertTrue(AjustesMega.directorio_publico())
        self.assertFalse(AjustesMega.registro_comprador_abierto())

    def test_el_campo_del_interruptor_no_se_puede_mandar_por_el_formulario_del_directorio(self):
        self.entrar()
        self.client.post(reverse('mega_directorio'), {'accion': 'abrir', 'motivo': 'x', 'registro_abierto': 'on'})
        self.assertFalse(AjustesMega.registro_comprador_abierto())


class ListaMuestraElRegistroTests(RegistroBase):
    def test_la_lista_muestra_el_estado_y_el_formulario_con_csrf(self):
        self.entrar()
        respuesta = self.client.get(reverse('mega_lista'))
        self.assertContains(respuesta, 'Registro de compradores cerrado')
        html = respuesta.content.decode()
        self.assertIn(f'action="{reverse("mega_registro")}"', html)
        self.assertIn('csrfmiddlewaretoken', html)
        self.pedir('abrir', 'Piloto')
        respuesta = self.client.get(reverse('mega_lista'))
        self.assertContains(respuesta, 'Registro de compradores abierto')
        self.assertContains(respuesta, 'Cerrar registro')

    def test_el_historial_nombra_cada_cambio(self):
        self.entrar()
        self.pedir('abrir', 'Piloto')
        self.pedir('cerrar', 'Pausa')
        respuesta = self.client.get(reverse('mega_historial'))
        self.assertContains(respuesta, 'Abrió el registro de compradores')
        self.assertContains(respuesta, 'Cerró el registro de compradores')

    def test_abierto_desde_la_pantalla_el_registro_de_compradores_responde_al_publico(self):
        self.entrar()
        self.pedir('abrir', 'Piloto')
        self.assertEqual(Client().get(reverse('comprador_registro')).status_code, 200)
        self.pedir('cerrar', 'Pausa')
        self.assertEqual(Client().get(reverse('comprador_registro')).status_code, 404)


class TextoDelInterruptorTests(RegistroBase):
    """Cerrar el registro solo frena el alta de cuentas nuevas: la pantalla lo dice."""

    FRASE = 'solo frena el alta de cuentas nuevas'
    EXISTENTES = 'quienes ya tienen cuenta siguen ingresando y ejerciendo sus derechos'

    def test_cerrado_el_texto_aclara_que_los_compradores_existentes_siguen(self):
        self.entrar()
        html = self.client.get(reverse('mega_lista')).content.decode()
        self.assertIn(self.EXISTENTES, html)
        self.assertNotIn('Al cerrarlo vuelve a verlo solo el superadmin', html)

    def test_abierto_el_texto_dice_que_cerrar_solo_frena_las_altas(self):
        self.entrar()
        self.pedir('abrir', 'Piloto')
        html = self.client.get(reverse('mega_lista')).content.decode()
        self.assertIn(self.FRASE, html)
        self.assertIn(self.EXISTENTES, html)
        self.assertNotIn('Al cerrarlo vuelve a verlo solo el superadmin', html)
