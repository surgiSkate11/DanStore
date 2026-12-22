"""Pulido P1 / T2 (S2, S3, S5): indicador de cantidad por tarjeta y pedido solo desde la página (sin WhatsApp)."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.urls import reverse

from ventas.tests_pedido_publico import PedidoBase

NODE = shutil.which('node')


def script_en_linea(html):
    """Último <script> sin src de la página (el de la tienda)."""
    return re.findall(r'<script>(.*?)</script>', html, re.S)[-1]


def cuerpo_de(texto, nombre):
    """Cuerpo (hasta la llave que cierra) de la primera llave que sigue a `nombre` dentro del script."""
    inicio = texto.index(nombre)
    llave = texto.index('{', inicio)
    nivel = 0
    for i in range(llave, len(texto)):
        nivel += {'{': 1, '}': -1}.get(texto[i], 0)
        if nivel == 0:
            return texto[llave:i + 1]
    raise AssertionError('llaves sin cerrar')


class IndicadorPorTarjetaTests(PedidoBase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        self.script = script_en_linea(self.html)

    def test_cada_tarjeta_tiene_su_insignia_dentro_de_la_imagen_y_fuera_del_boton(self):
        wrap = re.search(r'<div class="product-img-wrap">(.*?)<div class="product-info">', self.html, re.S).group(1)
        self.assertIn('class="card-qty-badge"', wrap)
        self.assertIn('aria-live="polite"', wrap)
        etiqueta = re.search(r'<span class="card-qty-badge"[^>]*>', wrap).group(0)
        self.assertIn('data-id="%d"' % self.pan.pk, etiqueta)
        for boton in re.findall(r'<button.*?</button>', wrap, re.S):
            self.assertNotIn('card-qty-badge', boton)

    def test_la_insignia_esta_oculta_con_cantidad_cero_y_va_arriba_a_la_derecha(self):
        self.assertRegex(self.html, r'\.card-qty-badge\s*\{[^}]*position:\s*absolute[^}]*top:[^}]*right:')
        self.assertRegex(self.html, r'\.card-qty-badge\[hidden\]\s*\{\s*display:\s*none')
        self.assertRegex(self.html, r'<span class="card-qty-badge"[^>]*\bhidden\b')

    def test_la_animacion_solo_corre_si_el_cliente_acepta_movimiento(self):
        self.assertRegex(
            self.html, r'@media \(prefers-reduced-motion: no-preference\)\s*\{[^@]*\.card-qty-badge\.pop')

    def test_render_cart_sincroniza_las_insignias(self):
        self.assertIn('function syncCardBadges()', self.script)
        self.assertIn('syncCardBadges();', cuerpo_de(self.script, 'function renderCart()'))
        sync = cuerpo_de(self.script, 'function syncCardBadges()')
        for pieza in ('state.cart', 'hidden', 'en el carrito', 'aria-label'):
            self.assertIn(pieza, sync)

    def test_la_insignia_no_vive_en_el_boton_de_agregar(self):
        self.assertNotIn('card-qty-badge', cuerpo_de(self.script, 'window.addToCart'))

    @skipUnless(NODE, 'node no está instalado')
    def test_el_script_de_la_tienda_tiene_sintaxis_valida(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / 'tienda.js'
            ruta.write_text(self.script, encoding='utf-8')
            r = subprocess.run([NODE, '--check', str(ruta)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)


class PedidoSoloDesdeLaPaginaTests(PedidoBase):
    """S3 (decisión del dueño, L3): sin botón de WhatsApp para pedir; la confirmación queda en la página."""

    def setUp(self):
        super().setUp()
        self.html = self.client.get(reverse('tienda_publica', args=[self.empresa.slug])).content.decode()
        self.script = script_en_linea(self.html)

    def test_el_js_no_arma_enlaces_de_whatsapp_ni_abre_ventanas(self):
        self.assertNotIn('btnCheckout', self.script)
        self.assertNotIn('whatsapp_url', self.script)
        self.assertNotIn('window.open(', self.script)
        self.assertNotIn('encodeURIComponent(msg)', self.script)
        self.assertNotIn('state.whatsapp', self.script)

    def test_el_pedido_se_envia_por_el_formulario_y_muestra_numero_estado_y_enlace(self):
        envio = cuerpo_de(self.script, "orderForm.addEventListener('submit'")
        self.assertIn('fetch(orderForm.action', envio)
        self.assertIn('showOrderDone(body)', envio)
        hecho = cuerpo_de(self.script, 'function showOrderDone(')
        for pieza in ('body.numero', 'body.estado', 'body.url'):
            self.assertIn(pieza, hecho)
        self.assertIn(f'action="{self.url}"', self.html)
