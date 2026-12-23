"""Mega sistema F4: las visitas a la tienda propia (/tienda/<slug>/) se cuentan con origen «directo»."""
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from .models import VisitaDia
from .tests_monitoreo import BaseMonitoreo, total, valor


class VisitasTiendaDirectaTests(BaseMonitoreo):
    def visitante(self):
        """Cliente con sesión de Django ya existente (no se crea una solo para contar)."""
        cliente = Client(REMOTE_ADDR='10.9.8.7')
        sesion = cliente.session
        sesion['otra_cosa'] = 1
        sesion.save()
        return cliente

    def tienda(self, cliente, slug='alfa'):
        respuesta = cliente.get(reverse('tienda_publica', args=[slug]))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_una_visita_con_sesion_suma_uno_con_origen_directo(self):
        self.tienda(self.visitante())
        fila_ = VisitaDia.objects.get(empresa=self.alfa)
        self.assertEqual((fila_.fecha, fila_.origen, fila_.total), (timezone.localdate(), 'directo', 1))

    def test_repetir_el_mismo_dia_en_la_misma_sesion_no_vuelve_a_contar(self):
        cliente = self.visitante()
        for _ in range(3):
            self.tienda(cliente)
        self.assertEqual(VisitaDia.objects.get(empresa=self.alfa).total, 1)

    def test_el_superadmin_no_cuenta(self):
        cliente = Client()
        cliente.force_login(self.superadmin)
        self.tienda(cliente)
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_sin_sesion_previa_no_cuenta_ni_crea_cookie_de_sesion(self):
        respuesta = self.tienda(Client())
        self.assertEqual(VisitaDia.objects.count(), 0)
        self.assertNotIn('sessionid', respuesta.cookies)

    def test_una_tienda_suspendida_no_cuenta(self):
        self.alfa.activa = False
        self.alfa.save(update_fields=['activa'])
        self.tienda(self.visitante())
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_un_post_no_cuenta(self):
        self.visitante().post(reverse('tienda_publica', args=['alfa']))
        self.assertEqual(VisitaDia.objects.count(), 0)

    def test_no_guarda_ip(self):
        cliente = self.visitante()
        self.tienda(cliente)
        guardado = ' '.join(str(v) for v in VisitaDia.objects.values_list('empresa_id', 'fecha', 'origen', 'total'))
        self.assertNotIn('10.9.8.7', guardado)
        self.assertNotIn('10.9.8.7', str(cliente.session['mega_visitas']))
        self.assertEqual(cliente.session['mega_visitas']['e'], [f'directo:{self.alfa.pk}'])

    def test_si_contar_falla_la_tienda_igual_responde(self):
        from unittest import mock
        with mock.patch('megasistema.visitas.registrar', side_effect=RuntimeError('boom')):
            with self.assertLogs('dashboard.views', level='ERROR'):
                self.tienda(self.visitante())

    def test_el_panel_y_la_ficha_muestran_la_visita_y_no_dicen_que_es_solo_del_directorio(self):
        self.tienda(self.visitante())
        panel = self.html('mega_monitoreo')
        self.assertEqual(total(panel, 'visitas'), '1')
        self.assertNotIn('aún no se cuentan', panel)
        self.assertNotIn('Visitas del directorio', panel)
        ficha = self.html('mega_ficha', self.alfa.pk)
        self.assertEqual(valor(ficha, 'visitas'), '1')
        self.assertNotIn('Visitas del directorio', ficha)
        self.assertNotIn('cuentan solo el directorio', ficha)
