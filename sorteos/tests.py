from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from empresas.testing import crear_empresa_con_dueno
from sorteos.testing import dar_consentimiento_de_sorteos
from sorteos.models import Premio, Sorteo, SorteoPremio
from ventas.models import Venta


class AislamientoSorteosTests(TestCase):
    """El ranking de un sorteo solo cuenta compras hechas en la propia empresa."""

    def setUp(self):
        self.empresa_a, self.dueno_a = crear_empresa_con_dueno('panaderia')
        self.empresa_b, _ = crear_empresa_con_dueno('cafeteria')

        # Cliente compartido: compró $10 en A y $100 en B.
        self.cliente = Cliente.objects.create(nombre='Cliente Compartido', ruc_cedula='3333333333')
        self.cliente.empresas.add(self.empresa_a, self.empresa_b)
        dar_consentimiento_de_sorteos(self.cliente, self.empresa_a)  # R3: solo participa quien lo aceptó
        venta_a = Venta.objects.create(empresa=self.empresa_a, cliente=self.cliente)
        venta_b = Venta.objects.create(empresa=self.empresa_b, cliente=self.cliente)
        Venta.objects.filter(pk=venta_a.pk).update(total=Decimal('10.00'))
        Venta.objects.filter(pk=venta_b.pk).update(total=Decimal('100.00'))

        # Consumidor final: una sola fila compartida por todas las empresas.
        self.consumidor_final = Cliente.objects.create(
            nombre='Consumidor Final Cafeteria Beto', ruc_cedula='9999999999',
        )
        self.consumidor_final.empresas.add(self.empresa_a, self.empresa_b)

        self.sorteo = Sorteo.objects.create(
            empresa=self.empresa_a, nombre='Ranking del viernes', tipo='ranking', criterio='todos',
        )
        premio = Premio.objects.create(empresa=self.empresa_a, nombre='Pan gratis', tipo='producto_gratis')
        SorteoPremio.objects.create(sorteo=self.sorteo, premio=premio)
        self.client.force_login(self.dueno_a)

    def participantes_del_ranking(self):
        respuesta = self.client.get(reverse('ejecutar_sorteo', args=[self.sorteo.pk]))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.context['participantes_data']

    def test_ranking_no_suma_compras_de_otra_empresa(self):
        participantes = {p['id']: p for p in self.participantes_del_ranking()}
        # $10 en A = 6 puntos (cada $5 = 3 puntos). Con las compras de B serían 66.
        self.assertEqual(participantes[self.cliente.pk]['puntos'], 6)

    def test_consumidor_final_compartido_no_participa(self):
        ids = {p['id'] for p in self.participantes_del_ranking()}
        self.assertNotIn(self.consumidor_final.pk, ids)
        self.assertNotIn(self.consumidor_final.pk, self.sorteo.obtener_participantes().values_list('pk', flat=True))

    def test_sorteo_de_otra_empresa_da_404(self):
        sorteo_b = Sorteo.objects.create(
            empresa=self.empresa_b, nombre='Sorteo de B', tipo='ruleta', criterio='todos',
        )
        for nombre_url in ['detalle_sorteo', 'ejecutar_sorteo', 'gestionar_participantes', 'gestionar_premios']:
            with self.subTest(nombre_url):
                respuesta = self.client.get(reverse(nombre_url, args=[sorteo_b.pk]))
                self.assertEqual(respuesta.status_code, 404)

    def test_lista_no_muestra_sorteos_de_otra_empresa(self):
        Sorteo.objects.create(empresa=self.empresa_b, nombre='Sorteo secreto de B', tipo='ruleta', criterio='todos')
        respuesta = self.client.get(reverse('lista_sorteos'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Sorteo secreto de B')


class XssJuegosSorteoTests(TestCase):
    """Los nombres de participantes y premios no pueden cortar el <script> del juego."""

    ATAQUE = '</script><script>alert(1)</script>'

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('panaderia')
        self.cliente = Cliente.objects.create(nombre=self.ATAQUE, ruc_cedula='1111111111')
        self.cliente.empresas.add(self.empresa)
        dar_consentimiento_de_sorteos(self.cliente, self.empresa)
        self.premio = Premio.objects.create(
            empresa=self.empresa, nombre=self.ATAQUE, tipo='producto_gratis',
        )
        self.client.force_login(self.dueno)

    def abrir_juego(self, tipo):
        sorteo = Sorteo.objects.create(
            empresa=self.empresa, nombre=f'Sorteo {tipo}', tipo=tipo, criterio='todos',
            cantidad_cofres=1,
        )
        SorteoPremio.objects.create(sorteo=sorteo, premio=self.premio)
        respuesta = self.client.get(reverse('ejecutar_sorteo', args=[sorteo.pk]))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_ningun_juego_inyecta_el_nombre_sin_escapar(self):
        for tipo in ['ruleta', 'cofre', 'caja', 'semaforo', 'ranking']:
            with self.subTest(tipo):
                html = self.abrir_juego(tipo).content.decode()
                self.assertNotIn('<script>alert(1)', html)
                self.assertIn('id="participantes-data"', html)
                self.assertIn('id="premios-data"', html)

    def test_el_js_escapa_los_nombres_antes_de_pintarlos_como_html(self):
        import re
        # `${...nombre...}` dentro de un innerHTML interpreta el nombre como HTML.
        sin_escapar = re.compile(r'\$\{(?!escaparHtml\()[^}]*nombre')
        for tipo in ['ruleta', 'cofre', 'caja', 'semaforo', 'ranking']:
            with self.subTest(tipo):
                html = self.abrir_juego(tipo).content.decode()
                self.assertIn('function escaparHtml(', html)
                self.assertEqual(sin_escapar.findall(html), [])

    def test_si_el_juego_llama_a_reset_ui_la_funcion_existe(self):
        # Si falla la red al registrar un premio, el juego llama a resetUI();
        # sin la función, el error de JavaScript deja la pantalla trabada.
        for tipo in ['ruleta', 'cofre', 'caja', 'semaforo', 'ranking']:
            with self.subTest(tipo):
                html = self.abrir_juego(tipo).content.decode()
                if 'resetUI()' in html:
                    self.assertIn('function resetUI(', html)

    def test_los_datos_llegan_intactos_al_juego(self):
        respuesta = self.abrir_juego('ruleta')
        participantes = respuesta.context['participantes_data']
        premios = respuesta.context['premios_data']
        self.assertEqual(participantes[0]['nombre'], self.ATAQUE)
        self.assertEqual(premios[0]['nombre'], self.ATAQUE)
