/* Interfaz (5.1.0): color de marca del negocio y filtro del menú lateral.
   El color llega solo como texto en <body data-brand-color="...">. Aquí se valida
   (#RRGGBB) y recién entonces se convierte en variables CSS; nunca se imprime en un <style>. */
(function () {
    'use strict';

    var RESPALDO = '#4338CA';
    var OSCURO = '#111827';
    var HEX = /^#[0-9a-fA-F]{6}$/;

    function aRgb(hex) {
        return [1, 3, 5].map(function (i) { return parseInt(hex.slice(i, i + 2), 16); });
    }

    function aHex(rgb) {
        return '#' + rgb.map(function (c) {
            var s = Math.max(0, Math.min(255, Math.round(c))).toString(16);
            return s.length === 1 ? '0' + s : s;
        }).join('').toUpperCase();
    }

    function luminancia(rgb) {
        var c = rgb.map(function (v) {
            var s = v / 255;
            return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
    }

    // Contraste del texto blanco sobre el color: (1 + 0.05) / (L + 0.05)
    function contrasteConBlanco(rgb) {
        return 1.05 / (luminancia(rgb) + 0.05);
    }

    function paleta(valor) {
        var hex = HEX.test(valor || '') ? valor : RESPALDO;
        var rgb = aRgb(hex);
        return {
            accent: aHex(rgb),
            hover: aHex(rgb.map(function (c) { return c * 0.85; })),          // 15 % más oscuro
            soft: aHex(rgb.map(function (c) { return c * 0.08 + 255 * 0.92; })), // 8 % de opacidad sobre blanco
            rgb: rgb.join(', '),
            onAccent: contrasteConBlanco(rgb) >= 4.5 ? '#FFFFFF' : OSCURO
        };
    }

    function aplicarColor() {
        var origen = document.body ? document.body.getAttribute('data-brand-color') : '';
        var p = paleta(origen);
        var estilo = document.documentElement.style;
        estilo.setProperty('--ds-accent', p.accent);
        estilo.setProperty('--ds-accent-hover', p.hover);
        estilo.setProperty('--ds-accent-soft', p.soft);
        estilo.setProperty('--ds-accent-rgb', p.rgb);
        estilo.setProperty('--ds-on-accent', p.onAccent);
    }

    function normalizar(texto) {
        return (texto || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim();
    }

    function iniciarFiltroDeMenu() {
        var campos = Array.prototype.slice.call(document.querySelectorAll('[data-ds-filtro]'));
        var menu = document.getElementById('ds-menu');
        if (!campos.length || !menu) return;
        var items = Array.prototype.slice.call(menu.querySelectorAll('[data-ds-item]'));
        var grupos = Array.prototype.slice.call(menu.querySelectorAll('[data-ds-grupo]'));
        var vacio = document.getElementById('ds-menu-vacio');

        function filtrar(texto) {
            var q = normalizar(texto);
            var visibles = 0;
            items.forEach(function (li) {
                var coincide = !q || normalizar(li.textContent).indexOf(q) !== -1;
                li.hidden = !coincide;
                if (coincide) visibles += 1;
            });
            grupos.forEach(function (g) {
                g.hidden = !g.querySelector('[data-ds-item]:not([hidden])');
            });
            if (vacio) vacio.hidden = visibles > 0 || !q;
        }

        campos.forEach(function (campo) {
            campo.addEventListener('input', function () {
                campos.forEach(function (otro) { if (otro !== campo) otro.value = campo.value; });
                filtrar(campo.value);
            });
            campo.addEventListener('keydown', function (e) {
                if (e.key === 'Escape' && campo.value) {
                    campos.forEach(function (c) { c.value = ''; });
                    filtrar('');
                } else if (e.key === 'Enter') {
                    var primero = menu.querySelector('[data-ds-item]:not([hidden]) a');
                    if (primero && campo.value) { e.preventDefault(); primero.focus(); }
                }
            });
        });
    }

    function iniciar() {
        aplicarColor();
        iniciarFiltroDeMenu();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', iniciar);
    } else {
        iniciar();
    }

    // Para pruebas en el navegador.
    window.interfazMarca = { paleta: paleta };
})();
