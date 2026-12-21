/* Interfaz (5.1.0): color de marca del negocio, filtro del menú lateral y menú lateral de tres estados
   (abierto, iconos y oculto; localStorage['ds.menu']) con grupos en acordeón. El grupo abierto lo decide solo el servidor en cada carga (el de la página
   actual); abrir o cerrar a mano no se guarda para la página siguiente.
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

    // ---- Menú lateral: estado, grupos y tooltip -------------------------------------------------
    var CLAVE_MODO = 'ds.menu';
    var MODOS = ['abierto', 'iconos', 'oculto'];
    // La etiqueta dice lo que hará el botón al pulsarlo (abierto → iconos → oculto → abierto).
    var ETIQUETAS = { abierto: 'Contraer menú', iconos: 'Ocultar menú', oculto: 'Mostrar menú' };

    function normalizarModo(modo) {
        return MODOS.indexOf(modo) !== -1 ? modo : 'abierto';
    }

    function siguienteModo(modo) {
        return MODOS[(MODOS.indexOf(normalizarModo(modo)) + 1) % MODOS.length];
    }

    function etiquetaModo(modo) {
        return ETIQUETAS[normalizarModo(modo)];
    }

    function leerAlmacen(clave, almacen) {
        try { return (almacen || window.localStorage).getItem(clave); } catch (e) { return null; }
    }

    function guardarAlmacen(clave, valor, almacen) {
        try { (almacen || window.localStorage).setItem(clave, valor); } catch (e) { /* sin localStorage: no se recuerda */ }
    }

    function leerModo(almacen) {
        return normalizarModo(leerAlmacen(CLAVE_MODO, almacen));
    }

    // Un grupo se ve abierto si es el de la página actual (lo marca el servidor) o mientras se filtra.
    function grupoAbierto(activo, filtrando) {
        return !!(filtrando || activo);
    }

    function sinMovimiento() {
        return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }

    function iniciarModoDelMenu() {
        var boton = document.querySelector('[data-ds-menu-modo]');
        var html = document.documentElement;
        var modo = leerModo();

        function aplicar() {
            html.setAttribute('data-menu', modo);
            if (!boton) return;
            var etiqueta = etiquetaModo(modo);
            boton.setAttribute('aria-expanded', modo === 'abierto' ? 'true' : 'false');
            boton.setAttribute('aria-label', etiqueta);
            boton.setAttribute('title', etiqueta);
        }

        aplicar();
        if (boton) {
            boton.addEventListener('click', function () {
                modo = siguienteModo(modo);
                guardarAlmacen(CLAVE_MODO, modo);
                aplicar();
            });
        }
    }

    function ponerGrupo(grupo, abierto, animar) {
        var boton = grupo.querySelector('.ds-grupo__boton');
        var cuerpo = grupo.querySelector('.ds-grupo__cuerpo');
        var lista = cuerpo ? cuerpo.querySelector('.ds-lista') : null;
        if (!boton || !cuerpo || !lista) return;
        boton.setAttribute('aria-expanded', abierto ? 'true' : 'false');
        var turno = (cuerpo._dsTurno = (cuerpo._dsTurno || 0) + 1);
        if (!animar || sinMovimiento()) {
            cuerpo.removeAttribute('data-anima');
            cuerpo.setAttribute('data-abierto', abierto ? 'true' : 'false');
            lista.hidden = !abierto;
            return;
        }
        var terminado = false;
        function terminar() {
            if (terminado || cuerpo._dsTurno !== turno) return;
            terminado = true;
            cuerpo.removeEventListener('transitionend', terminar);
            cuerpo.removeAttribute('data-anima');
            if (!abierto) lista.hidden = true;
        }
        cuerpo.setAttribute('data-anima', '');
        cuerpo.addEventListener('transitionend', terminar);
        window.setTimeout(terminar, 350);
        if (abierto) {
            lista.hidden = false;
            void cuerpo.offsetHeight; // fija la altura 0fr antes de pasar a 1fr
        }
        cuerpo.setAttribute('data-abierto', abierto ? 'true' : 'false');
    }

    // Acordeón del menú. El estado inicial ya viene en el HTML del servidor: aquí NO se reaplica al cargar
    // (restaurar grupos después del primer pintado era lo que hacía parpadear el menú).
    // Devuelve la función que reaplica el estado al empezar o terminar un filtro.
    function iniciarGrupos(menu) {
        var grupos = Array.prototype.slice.call(menu.querySelectorAll('[data-ds-grupo]'))
            .filter(function (g) { return g.querySelector('.ds-grupo__boton'); });
        var filtrando = false;

        function reaplicar(animar) {
            grupos.forEach(function (g) {
                ponerGrupo(g, grupoAbierto(g.getAttribute('data-activo') === 'true', filtrando), animar);
            });
        }

        grupos.forEach(function (g) {
            var boton = g.querySelector('.ds-grupo__boton');
            boton.addEventListener('click', function () {
                var abrir = boton.getAttribute('aria-expanded') !== 'true';
                ponerGrupo(g, abrir, true); // solo durante esta página: no se guarda
            });
        });

        return function (estaFiltrando) {
            filtrando = !!estaFiltrando;
            reaplicar(false);
        };
    }

    // Tooltip del modo iconos: aparece con el mouse y con el foco del teclado (Escape lo cierra).
    function iniciarTooltipDelMenu(menu) {
        var tip = document.createElement('div');
        tip.id = 'ds-tip';
        tip.className = 'ds-tip';
        tip.setAttribute('aria-hidden', 'true'); // el nombre accesible ya está en el texto visually-hidden
        tip.hidden = true;
        document.body.appendChild(tip);

        function enModoIconos() {
            return document.documentElement.getAttribute('data-menu') === 'iconos' &&
                !!window.matchMedia && window.matchMedia('(min-width: 1200px)').matches;
        }
        function etiquetaDe(enlace) {
            var rotulo = enlace.querySelector('span');
            var nodo = rotulo ? rotulo.firstChild : null;
            var texto = nodo && nodo.nodeType === 3 ? nodo.nodeValue : (rotulo || enlace).textContent;
            return (texto || '').trim();
        }
        function mostrar(enlace) {
            if (!enModoIconos()) return;
            var texto = etiquetaDe(enlace);
            if (!texto) return;
            var caja = enlace.getBoundingClientRect();
            tip.textContent = texto;
            tip.style.left = Math.round(caja.right + 8) + 'px';
            tip.style.top = Math.round(caja.top + caja.height / 2) + 'px';
            tip.hidden = false;
        }
        function ocultar() { tip.hidden = true; }
        function enlaceDe(e) { return e.target && e.target.closest ? e.target.closest('.ds-link') : null; }

        menu.addEventListener('mouseover', function (e) { var a = enlaceDe(e); if (a) mostrar(a); });
        menu.addEventListener('mouseout', ocultar);
        menu.addEventListener('focusin', function (e) { var a = enlaceDe(e); if (a) mostrar(a); else ocultar(); });
        menu.addEventListener('focusout', ocultar);
        menu.addEventListener('keydown', function (e) { if (e.key === 'Escape') ocultar(); });
        var cuerpo = menu.querySelector('.ds-sidebar__body');
        if (cuerpo) cuerpo.addEventListener('scroll', ocultar);
    }

    function iniciarFiltroDeMenu() {
        var campos = Array.prototype.slice.call(document.querySelectorAll('[data-ds-filtro]'));
        var menu = document.getElementById('ds-menu');
        if (!menu) return;
        var items = Array.prototype.slice.call(menu.querySelectorAll('[data-ds-item]'));
        var grupos = Array.prototype.slice.call(menu.querySelectorAll('[data-ds-grupo]'));
        var vacio = document.getElementById('ds-menu-vacio');
        var reaplicarGrupos = iniciarGrupos(menu);
        iniciarTooltipDelMenu(menu);
        if (!campos.length) return;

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
            // Mientras se filtra se abren todos los grupos; al borrar el texto vuelve el grupo de la página actual.
            reaplicarGrupos(!!q);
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
        iniciarModoDelMenu();
        iniciarFiltroDeMenu();
        activarAnimaciones();
    }

    // El <head> pone `ds-sin-animacion` en <html> para que nada se anime mientras carga la página;
    // se quita tras el primer cuadro pintado y desde ahí abrir/cerrar grupos y cambiar el modo animan.
    function activarAnimaciones() {
        var quitar = function () { document.documentElement.classList.remove('ds-sin-animacion'); };
        if (window.requestAnimationFrame) {
            window.requestAnimationFrame(function () { window.requestAnimationFrame(quitar); });
        } else {
            window.setTimeout(quitar, 50);
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', iniciar);
    } else {
        iniciar();
    }

    // Para pruebas en el navegador.
    window.interfazMarca = { paleta: paleta };
    window.interfazMenu = {
        MODOS: MODOS,
        normalizarModo: normalizarModo,
        siguienteModo: siguienteModo,
        etiquetaModo: etiquetaModo,
        leerModo: leerModo,
        grupoAbierto: grupoAbierto
    };
})();
