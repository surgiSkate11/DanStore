"""Mega sistema T6 (S9 de odd/tasks/mega-m1.md): el superadmin abre o cierra el directorio con motivo y registro.

Todo se prueba por el cliente de pruebas (lo que recibe cada rol) y por el servicio `activacion.cambiar_directorio`.
"""
import re

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from . import activacion
from .models import AjustesMega, CambioMega, escritura_del_servicio
from .tests import BaseMega, CLAVE

ABIERTO = 'Directorio abierto al público'
CERRADO = 'Directorio cerrado al público'


def abierto():
    return AjustesMega.objects.filter(publico=True).exists()


class DirectorioBase(BaseMega):
    def pedir_directorio(self, accion='abrir', motivo='Fin del piloto', cliente=None, **extra):
        datos = {'accion': accion, 'motivo': motivo}
        datos.update(extra)
        return (cliente or self.client).post(reverse('mega_directorio'), datos)

    def abrir_con_servicio(self, motivo='Fin del piloto'):
        return activacion.cambiar_directorio(self.superadmin, True, motivo)

    def registros(self):
        return list(CambioMega.objects.filter(accion__in=['abrir_directorio', 'cerrar_directorio']))


class AccesoDirectorioTests(DirectorioBase):
    def test_la_ruta_vive_bajo_saas_mega(self):
        self.assertEqual(reverse('mega_directorio'), '/saas/mega/directorio/')

    def test_anonimo_va_al_login_y_no_cambia_nada(self):
        respuesta = self.pedir_directorio()
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('login', respuesta['Location'])
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])

    def test_dueno_y_empleado_reciben_403_y_no_cambian_nada(self):
        for usuario in (self.dueno, self.empleado):
            self.client.force_login(usuario)
            self.assertEqual(self.pedir_directorio().status_code, 403)
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])

    def test_get_responde_405_y_no_cambia_nada(self):
        self.entrar()
        self.assertEqual(self.client.get(reverse('mega_directorio')).status_code, 405)
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])

    def test_sin_token_csrf_se_rechaza(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.superadmin)
        self.assertEqual(self.pedir_directorio(cliente=cliente).status_code, 403)
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])

    def test_con_token_csrf_funciona(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.superadmin)
        pagina = cliente.get(reverse('mega_lista'))
        token = pagina.cookies['csrftoken'].value
        respuesta = self.pedir_directorio(cliente=cliente, csrfmiddlewaretoken=token)
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(abierto())


class CambiarPorVistaTests(DirectorioBase):
    def test_sin_motivo_no_cambia_nada_y_avisa(self):
        self.entrar()
        for motivo in ('', '   ', None):
            datos = {'accion': 'abrir'} if motivo is None else {'accion': 'abrir', 'motivo': motivo}
            respuesta = self.client.post(reverse('mega_directorio'), datos, follow=True)
            self.assertIn(activacion.MENSAJE_SIN_MOTIVO, self.mensajes(respuesta))
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])

    def test_accion_desconocida_no_cambia_nada(self):
        self.entrar()
        for accion in ('', 'borrar', 'ABRIR'):
            respuesta = self.pedir_directorio(accion=accion)
            self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])
        self.assertEqual(AjustesMega.objects.filter(publico=True).count(), 0)

    def test_abrir_cambia_publico_y_registra_quien_cuando_y_motivo(self):
        self.entrar()
        respuesta = self.pedir_directorio('abrir', '  Fin del piloto  ')
        self.assertRedirects(respuesta, reverse('mega_lista'))
        self.assertTrue(abierto())
        (cambio,) = self.registros()
        self.assertEqual((cambio.accion, cambio.motivo, cambio.usuario, cambio.usuario_nombre),
                         ('abrir_directorio', 'Fin del piloto', self.superadmin, 'super'))
        self.assertIsNone(cambio.empresa)
        self.assertIsNotNone(cambio.creado)

    def test_cerrar_cambia_publico_y_registra(self):
        self.abrir_con_servicio()
        self.entrar()
        self.pedir_directorio('cerrar', 'Vuelve el piloto')
        self.assertFalse(abierto())
        self.assertEqual(AjustesMega.objects.count(), 1)
        acciones = [(c.accion, c.motivo, c.usuario_nombre) for c in reversed(self.registros())]
        self.assertEqual(acciones, [('abrir_directorio', 'Fin del piloto', 'super'),
                                    ('cerrar_directorio', 'Vuelve el piloto', 'super')])

    def test_toast_de_exito_al_abrir_y_cerrar(self):
        self.entrar()
        respuesta = self.client.post(reverse('mega_directorio'), {'accion': 'abrir', 'motivo': 'Listo'}, follow=True)
        self.assertIn('Directorio abierto al público.', self.mensajes(respuesta))
        respuesta = self.client.post(reverse('mega_directorio'), {'accion': 'cerrar', 'motivo': 'Pausa'}, follow=True)
        self.assertIn('Directorio cerrado al público.', self.mensajes(respuesta))

    def test_repetir_el_estado_no_escribe_ni_registra(self):
        self.entrar()
        # cerrado -> cerrar
        respuesta = self.client.post(reverse('mega_directorio'), {'accion': 'cerrar', 'motivo': 'Otra vez'}, follow=True)
        self.assertIn(activacion.MENSAJE_DIRECTORIO_YA_CERRADO, self.mensajes(respuesta))
        self.assertEqual(self.registros(), [])
        # abierto -> abrir
        self.pedir_directorio('abrir', 'Primera')
        antes = AjustesMega.objects.get().actualizado_en
        respuesta = self.client.post(reverse('mega_directorio'), {'accion': 'abrir', 'motivo': 'Segunda'}, follow=True)
        self.assertIn(activacion.MENSAJE_DIRECTORIO_YA_ABIERTO, self.mensajes(respuesta))
        self.assertEqual([c.motivo for c in self.registros()], ['Primera'])
        self.assertEqual(AjustesMega.objects.get().actualizado_en, antes)
        self.assertTrue(abierto())

    def test_servicio_devuelve_resultado(self):
        sin_motivo = activacion.cambiar_directorio(self.superadmin, True, ' ')
        self.assertEqual((sin_motivo.ok, sin_motivo.mensaje), (False, activacion.MENSAJE_SIN_MOTIVO))
        ya = activacion.cambiar_directorio(self.superadmin, False, 'x')
        self.assertEqual((ya.ok, ya.mensaje), (False, activacion.MENSAJE_DIRECTORIO_YA_CERRADO))
        hecho = self.abrir_con_servicio()
        self.assertTrue(hecho.ok)
        self.assertEqual(hecho.cambio.accion, 'abrir_directorio')
        self.assertEqual(AjustesMega.objects.count(), 1)

    def test_el_intento_sin_efecto_no_deja_fila_de_ajustes(self):
        activacion.cambiar_directorio(self.superadmin, False, 'Nada que cerrar')
        self.assertEqual(AjustesMega.objects.count(), 0)
        self.assertEqual(self.registros(), [])


class ListaDirectorioTests(DirectorioBase):
    def test_lista_muestra_estado_cerrado_y_formulario_con_motivo(self):
        self.entrar()
        respuesta = self.client.get(reverse('mega_lista'))
        self.assertContains(respuesta, CERRADO)
        self.assertNotContains(respuesta, ABIERTO)
        html = respuesta.content.decode()
        self.assertIn(f'action="{reverse("mega_directorio")}"', html)
        self.assertIn('name="motivo"', html)
        self.assertIn('name="accion" value="abrir"', html)
        self.assertNotIn('name="accion" value="cerrar"', html)
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertContains(respuesta, 'piloto cerrado')

    def test_lista_muestra_estado_abierto_y_ofrece_cerrar(self):
        self.abrir_con_servicio()
        self.entrar()
        respuesta = self.client.get(reverse('mega_lista'))
        self.assertContains(respuesta, ABIERTO)
        self.assertNotContains(respuesta, CERRADO)
        # La lista tiene dos formularios (directorio y registro de compradores, F8): se mira solo el del directorio.
        formulario = re.search(r'<form[^>]*action="%s".*?</form>' % reverse('mega_directorio'),
                               respuesta.content.decode(), re.S).group(0)
        self.assertIn('name="accion" value="cerrar"', formulario)
        self.assertNotIn('name="accion" value="abrir"', formulario)

    def test_el_dueno_no_ve_el_formulario(self):
        self.client.force_login(self.dueno)
        self.assertEqual(self.client.get(reverse('mega_lista')).status_code, 403)


class HistorialDirectorioTests(DirectorioBase):
    def test_el_historial_global_muestra_quien_cuando_y_motivo(self):
        self.entrar()
        self.pedir_directorio('abrir', 'Se acabó el piloto')
        self.pedir_directorio('cerrar', 'Ajuste de categorías')
        respuesta = self.client.get(reverse('mega_historial'))
        self.assertContains(respuesta, 'Abrió el directorio')
        self.assertContains(respuesta, 'Cerró el directorio')
        self.assertContains(respuesta, 'Se acabó el piloto')
        self.assertContains(respuesta, 'Ajuste de categorías')
        self.assertContains(respuesta, 'super')
        cambio = self.registros()[0]
        self.assertContains(respuesta, cambio.creado.astimezone().strftime('%d/%m/%Y'))
        self.assertContains(respuesta, 'Directorio del mega sistema')

    def test_las_fichas_de_negocio_no_muestran_cambios_del_directorio(self):
        self.abrir_con_servicio('Solo el directorio')
        self.entrar()
        self.assertNotContains(self.client.get(reverse('mega_ficha', args=[self.empresa.pk])), 'Solo el directorio')

    def test_activar_un_negocio_sigue_registrandose_y_mostrandose_igual(self):
        activacion.cambiar(self.empresa, self.superadmin, True, 'Piloto del negocio')
        self.abrir_con_servicio()
        self.entrar()
        respuesta = self.client.get(reverse('mega_historial'))
        self.assertContains(respuesta, 'Activó')
        self.assertContains(respuesta, 'Piloto del negocio')
        self.assertEqual(CambioMega.objects.get(accion='activar').empresa, self.empresa)
        self.assertContains(self.client.get(reverse('mega_ficha', args=[self.empresa.pk])), 'Piloto del negocio')


class RegistroInmutableTests(DirectorioBase):
    def test_el_registro_no_se_edita_ni_borra(self):
        self.abrir_con_servicio()
        cambio = self.registros()[0]
        cambio.motivo = 'Reescrito'
        with self.assertRaises(ValueError):
            cambio.save()
        with self.assertRaises(ValueError):
            cambio.delete()
        with self.assertRaises(ValueError):
            CambioMega.objects.filter(pk=cambio.pk).update(motivo='Reescrito')
        with self.assertRaises(ValueError):
            CambioMega.objects.filter(pk=cambio.pk).delete()
        self.assertEqual([c.motivo for c in self.registros()], ['Fin del piloto'])

    def test_el_registro_no_se_crea_fuera_del_servicio(self):
        with self.assertRaises(ValueError):
            CambioMega.objects.create(accion='abrir_directorio', motivo='Falso', empresa_nombre='x')
        self.assertEqual(self.registros(), [])

    def test_panel_generico_no_edita_ni_borra_el_registro(self):
        self.abrir_con_servicio()
        cambio = self.registros()[0]
        self.entrar()
        datos = {'empresa_nombre': 'x', 'empresa_slug': 'x', 'accion': 'cerrar_directorio',
                 'motivo': 'Reescrito', 'usuario_nombre': 'x', 'plan_nombre': ''}
        self.client.post(reverse('saas_editar_registro', args=['megasistema', 'cambiomega', cambio.pk]), datos)
        self.client.post(reverse('saas_eliminar_registro', args=['megasistema', 'cambiomega', cambio.pk]))
        self.client.post(reverse('saas_crear_registro', args=['megasistema', 'cambiomega']), datos)
        cambio.refresh_from_db()
        self.assertEqual((cambio.accion, cambio.motivo), ('abrir_directorio', 'Fin del piloto'))
        self.assertEqual(len(self.registros()), 1)


class PublicoSoloPorElServicioTests(DirectorioBase):
    def test_crear_con_publico_fuera_del_servicio_se_rechaza(self):
        with self.assertRaises(ValueError):
            AjustesMega.objects.create(publico=True)
        with self.assertRaises(ValueError):
            AjustesMega(publico=True).save()
        with self.assertRaises(ValueError):
            AjustesMega.objects.update_or_create(pk=1, defaults={'publico': True})
        with self.assertRaises(ValueError):
            AjustesMega.objects.bulk_create([AjustesMega(pk=1, publico=True)])
        self.assertFalse(abierto())

    def test_crear_cerrado_si_se_puede(self):
        self.assertFalse(AjustesMega.objects.create().publico)
        self.assertFalse(AjustesMega.de().publico)

    def test_cambiar_publico_de_una_fila_existente_fuera_del_servicio_se_rechaza(self):
        ajustes = AjustesMega.de()
        ajustes.publico = True
        for kwargs in ({}, {'update_fields': ['publico']}):
            with self.assertRaises(ValueError):
                ajustes.save(**kwargs)
        with self.assertRaises(ValueError):
            AjustesMega.objects.filter(pk=ajustes.pk).update(publico=True)
        with self.assertRaises(ValueError):
            AjustesMega.objects.bulk_update([ajustes], ['publico'])
        self.assertFalse(abierto())
        # y al revés: cerrar uno abierto tampoco
        self.abrir_con_servicio()
        ajustes = AjustesMega.objects.get()
        ajustes.publico = False
        with self.assertRaises(ValueError):
            ajustes.save()
        with self.assertRaises(ValueError):
            AjustesMega.objects.update(publico=False)
        self.assertTrue(abierto())

    def test_una_instancia_nueva_con_la_misma_pk_no_cierra_el_directorio(self):
        self.abrir_con_servicio()
        with self.assertRaises(ValueError):
            AjustesMega(pk=1, publico=False).save()  # copia desactualizada: el valor guardado manda
        self.assertTrue(abierto())

    def test_borrar_el_directorio_abierto_se_rechaza_pero_el_cerrado_si(self):
        self.abrir_con_servicio()
        with self.assertRaises(ValueError):
            AjustesMega.objects.get().delete()
        with self.assertRaises(ValueError):
            AjustesMega.objects.all().delete()
        self.assertTrue(abierto())
        activacion.cambiar_directorio(self.superadmin, False, 'Cerrar')
        AjustesMega.objects.get().delete()
        self.assertEqual(AjustesMega.objects.count(), 0)

    def test_la_autorizacion_no_se_queda_abierta_despues_del_servicio(self):
        self.abrir_con_servicio()
        activacion.cambiar_directorio(self.superadmin, True, 'Repetido')  # sin efecto
        ajustes = AjustesMega.objects.get()
        ajustes.publico = False
        with self.assertRaises(ValueError):
            ajustes.save()

    def test_otros_campos_si_se_pueden_guardar(self):
        ajustes = AjustesMega.de()
        ajustes.save()
        self.assertEqual(AjustesMega.objects.filter(pk=ajustes.pk).update(actualizado_en=ajustes.actualizado_en), 1)

    def test_panel_generico_no_abre_ni_cierra_el_directorio(self):
        ajustes = AjustesMega.de()
        self.entrar()
        editar = reverse('saas_editar_registro', args=['megasistema', 'ajustesmega', ajustes.pk])
        self.assertEqual(self.client.get(editar).status_code, 200)
        self.client.post(editar, {'publico': 'on'})
        self.assertFalse(abierto())
        self.client.post(reverse('saas_crear_registro', args=['megasistema', 'ajustesmega']), {'publico': 'on'})
        self.assertFalse(abierto())
        self.assertEqual(self.registros(), [])
        # abierto por el servicio: el panel no lo cierra ni lo borra
        self.abrir_con_servicio()
        self.client.post(editar, {})
        self.client.post(reverse('saas_eliminar_registro', args=['megasistema', 'ajustesmega', ajustes.pk]))
        self.assertTrue(abierto())
        self.assertEqual(len(self.registros()), 1)

    def test_el_helper_de_pruebas_puede_abrir_con_la_bandera_del_servicio(self):
        with escritura_del_servicio():
            AjustesMega.objects.update_or_create(pk=1, defaults={'publico': True})
        self.assertTrue(abierto())


class ExplorarSegunElInterruptorTests(DirectorioBase):
    def test_abrir_publica_el_directorio_y_cerrar_lo_vuelve_a_ocultar(self):
        anonimo = Client()
        self.assertEqual(anonimo.get(reverse('explorar_inicio')).status_code, 404)
        self.entrar()
        self.pedir_directorio('abrir', 'Lanzamiento')
        self.assertEqual(anonimo.get(reverse('explorar_inicio')).status_code, 200)
        self.pedir_directorio('cerrar', 'Pausa')
        self.assertEqual(anonimo.get(reverse('explorar_inicio')).status_code, 404)
