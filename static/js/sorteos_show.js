/*
 * Show de TV: utilidades compartidas por las pantallas de juego de sorteos (ruleta, cofre, caja).
 *
 * - Sonido con Web Audio API (sin archivos externos). Apagado por defecto: no se crea ningún
 *   AudioContext hasta que la persona pulsa el botón «Sonido».
 * - Con prefers-reduced-motion: reduce no hay confeti, destellos, redoble visual ni cuenta atrás.
 * - Sin dependencias. Al cargar no toca el DOM: todo se activa con SorteosShow.init().
 */
(function (global) {
    'use strict';

    var sonidoActivo = false;
    var audio = null;
    var ruido = null;
    var rodillo = null;
    var particulas = [];
    var animando = false;
    var ultimoCuadro = 0;
    var tokenCuenta = 0;
    var iniciado = false;

    var COLORES = ['#facc15', '#f43f5e', '#22d3ee', '#a3e635', '#c084fc', '#fb923c', '#ffffff', '#ec4899'];

    function doc() { return global.document; }

    function reduced() {
        try {
            return !!(global.matchMedia && global.matchMedia('(prefers-reduced-motion: reduce)').matches);
        } catch (e) {
            return false;
        }
    }

    function sleep(ms) {
        return new Promise(function (resolver) { global.setTimeout(resolver, ms); });
    }

    function esc(texto) {
        var mapa = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
        return String(texto == null ? '' : texto).replace(/[&<>"']/g, function (c) { return mapa[c]; });
    }

    /* Región viva para lectores de pantalla (#showEstado). */
    function announce(texto) {
        var d = doc();
        var el = d && d.getElementById('showEstado');
        if (el) el.textContent = texto;
    }

    /* ------------------------------ Sonido ------------------------------ */

    function contexto() {
        if (!sonidoActivo) return null;
        var AC = global.AudioContext || global.webkitAudioContext;
        if (!AC) return null;
        if (!audio) audio = new AC();
        if (audio.state === 'suspended' && audio.resume) audio.resume();
        return audio;
    }

    function nota(ac, destino, tipo, f0, f1, t0, dur, vol) {
        var osc = ac.createOscillator();
        var gan = ac.createGain();
        osc.type = tipo;
        osc.frequency.setValueAtTime(f0, t0);
        if (f1 && f1 !== f0) osc.frequency.exponentialRampToValueAtTime(f1, t0 + dur);
        gan.gain.setValueAtTime(0.0001, t0);
        gan.gain.linearRampToValueAtTime(vol, t0 + Math.min(0.02, dur / 4));
        gan.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
        osc.connect(gan);
        gan.connect(destino);
        osc.start(t0);
        osc.stop(t0 + dur + 0.02);
    }

    function golpe(ac, destino, t0, vol, corte) {
        if (!ruido || ruido.ctx !== ac) {
            var largo = Math.max(8, Math.floor(ac.sampleRate * 0.06));
            var buf = ac.createBuffer(1, largo, ac.sampleRate);
            var datos = buf.getChannelData(0);
            for (var i = 0; i < largo; i++) datos[i] = (Math.random() * 2 - 1) * (1 - i / largo);
            ruido = { ctx: ac, buf: buf };
        }
        var fuente = ac.createBufferSource();
        fuente.buffer = ruido.buf;
        var filtro = ac.createBiquadFilter();
        filtro.type = 'lowpass';
        filtro.frequency.value = corte;
        var gan = ac.createGain();
        gan.gain.setValueAtTime(vol, t0);
        gan.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.06);
        fuente.connect(filtro);
        filtro.connect(gan);
        gan.connect(destino);
        fuente.start(t0);
    }

    function detenerRodillo() {
        if (!rodillo || !audio) { rodillo = null; return; }
        try {
            rodillo.gain.cancelScheduledValues(audio.currentTime);
            rodillo.gain.setValueAtTime(0, audio.currentTime);
        } catch (e) { /* sin audio */ }
        rodillo = null;
    }

    function sound(tipo, opts) {
        if (!sonidoActivo) return;
        try {
            var ac = contexto();
            if (!ac) return;
            var t = ac.currentTime;
            var d = ac.destination;
            if (tipo === 'tick') {
                nota(ac, d, 'sine', 800, 1200, t, 0.05, 0.09);
            } else if (tipo === 'on') {
                nota(ac, d, 'triangle', 523.25, 523.25, t, 0.12, 0.1);
                nota(ac, d, 'triangle', 783.99, 783.99, t + 0.1, 0.18, 0.1);
            } else if (tipo === 'beep') {
                var ultimo = !!(opts && opts.final);
                nota(ac, d, 'square', ultimo ? 880 : 440, ultimo ? 880 : 440, t, ultimo ? 0.45 : 0.18, 0.06);
            } else if (tipo === 'drum') {
                detenerRodillo();
                var dur = (opts && opts.dur) || 3;
                var gr = ac.createGain();
                gr.gain.setValueAtTime(1, t);
                gr.connect(d);
                rodillo = gr;
                for (var x = 0; x < dur;) {
                    golpe(ac, gr, t + x, 0.18 + 0.4 * (x / dur), 500 + 500 * (x / dur));
                    x += 0.14 - 0.105 * (x / dur);
                }
            } else if (tipo === 'reveal') {
                nota(ac, d, 'sawtooth', 200, 1400, t, 0.7, 0.07);
                golpe(ac, d, t + 0.7, 0.6, 900);
            } else if (tipo === 'rumble') {
                nota(ac, d, 'sawtooth', 52, 46, t, 1.4, 0.12);
                nota(ac, d, 'sawtooth', 55, 48, t, 1.4, 0.1);
            } else if (tipo === 'win') {
                detenerRodillo();
                var arpegio = [523.25, 659.25, 783.99, 1046.5];
                arpegio.forEach(function (f, i) { nota(ac, d, 'triangle', f, f, t + i * 0.12, 0.5, 0.14); });
                arpegio.forEach(function (f) { nota(ac, d, 'sawtooth', f, f, t + 0.5, 1.6, 0.04); });
                [1568, 2093, 1568, 2637].forEach(function (f, i) { nota(ac, d, 'sine', f, f, t + 0.55 + i * 0.14, 0.3, 0.05); });
            } else if (tipo === 'lose') {
                detenerRodillo();
                nota(ac, d, 'sawtooth', 300, 50, t, 0.6, 0.1);
            }
        } catch (e) { /* el sonido nunca debe romper el sorteo */ }
    }

    function soundEnabled() { return sonidoActivo; }

    function toggleSound(boton) {
        sonidoActivo = !sonidoActivo;
        var d = doc();
        var b = boton || (d && d.getElementById('btnSonido'));
        if (b) {
            b.setAttribute('aria-pressed', sonidoActivo ? 'true' : 'false');
            if (b.classList) b.classList.toggle('is-on', sonidoActivo);
        }
        announce(sonidoActivo ? 'Sonido activado.' : 'Sonido apagado.');
        if (sonidoActivo) {
            sound('on');
        } else {
            detenerRodillo();
        }
        return sonidoActivo;
    }

    /* --------------------------- Pantalla completa --------------------------- */

    function fullscreen() {
        var d = doc();
        if (!d) return;
        if (d.fullscreenElement) {
            if (d.exitFullscreen) d.exitFullscreen();
            return;
        }
        var el = d.documentElement;
        if (el.requestFullscreen) {
            var p = el.requestFullscreen();
            if (p && p.catch) p.catch(function () { announce('Tu navegador no permitió la pantalla completa.'); });
        }
    }

    /* ------------------------------ Confeti ------------------------------ */

    function confetti(opts) {
        if (reduced()) return;
        var d = doc();
        if (!d) return;
        var cv = d.getElementById('showConfeti');
        if (!cv) {
            cv = d.createElement('canvas');
            cv.id = 'showConfeti';
            cv.className = 'show-confeti';
            cv.setAttribute('aria-hidden', 'true');
            d.body.appendChild(cv);
        }
        cv.width = global.innerWidth;
        cv.height = global.innerHeight;
        cv.style.display = 'block';
        var n = (opts && opts.count) || 200;
        var W = cv.width;
        var H = cv.height;
        for (var i = 0; i < n; i++) {
            var lado = i % 3;
            var p = {
                w: 6 + Math.random() * 9,
                h: 8 + Math.random() * 12,
                rot: Math.random() * 6.28,
                vr: (Math.random() - 0.5) * 0.4,
                fase: Math.random() * 6.28,
                color: COLORES[Math.floor(Math.random() * COLORES.length)]
            };
            if (lado === 2) {
                p.x = Math.random() * W;
                p.y = -20 - Math.random() * H * 0.4;
                p.vx = (Math.random() - 0.5) * 2;
                p.vy = 2 + Math.random() * 3;
            } else {
                var angulo = (lado === 0 ? -65 : -115) + (Math.random() - 0.5) * 30;
                var vel = 14 + Math.random() * 12;
                p.x = lado === 0 ? 0 : W;
                p.y = H;
                p.vx = Math.cos(angulo * Math.PI / 180) * vel;
                p.vy = Math.sin(angulo * Math.PI / 180) * vel * (H / 900 + 0.4);
            }
            particulas.push(p);
        }
        if (!animando) {
            animando = true;
            ultimoCuadro = 0;
            global.requestAnimationFrame(cuadro);
        }
    }

    function cuadro(ts) {
        var d = doc();
        var cv = d && d.getElementById('showConfeti');
        if (!cv) { animando = false; particulas = []; return; }
        var c = cv.getContext('2d');
        var dt = ultimoCuadro ? Math.min(2.5, (ts - ultimoCuadro) / 16.67) : 1;
        ultimoCuadro = ts;
        c.clearRect(0, 0, cv.width, cv.height);
        for (var i = particulas.length - 1; i >= 0; i--) {
            var p = particulas[i];
            p.vy += 0.2 * dt;
            p.vx *= Math.pow(0.99, dt);
            if (p.vy > 5) p.vy *= Math.pow(0.95, dt);
            p.fase += 0.08 * dt;
            p.x += (p.vx + Math.sin(p.fase) * 0.9) * dt;
            p.y += p.vy * dt;
            p.rot += p.vr * dt;
            if (p.y > cv.height + 30 || p.x < -60 || p.x > cv.width + 60) {
                particulas.splice(i, 1);
                continue;
            }
            c.save();
            c.translate(p.x, p.y);
            c.rotate(p.rot);
            c.scale(1, Math.cos(p.fase * 1.3));
            c.fillStyle = p.color;
            c.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
            c.restore();
        }
        if (particulas.length) {
            global.requestAnimationFrame(cuadro);
        } else {
            animando = false;
            c.clearRect(0, 0, cv.width, cv.height);
            cv.style.display = 'none';
        }
    }

    /* ----------------------- Destello, tensión y tambores ----------------------- */

    function crear(clase, id, atributos) {
        var d = doc();
        var el = d.getElementById(id);
        if (el) return el;
        el = d.createElement('div');
        el.id = id;
        el.className = clase;
        el.setAttribute('aria-hidden', 'true');
        if (atributos) atributos(el);
        d.body.appendChild(el);
        return el;
    }

    function reiniciarAnimacion(el, clase) {
        el.classList.remove(clase);
        void el.offsetWidth;
        el.classList.add(clase);
    }

    /* Un solo destello amplio y breve (nunca más de uno por segundo). */
    function flash() {
        if (reduced() || !doc()) return;
        reiniciarAnimacion(crear('show-destello', 'showDestello'), 'activo');
    }

    /* Viñeta de suspenso: 0 = nada, 1 = máxima. */
    function tension(nivel) {
        var d = doc();
        if (!d) return;
        var v = Math.max(0, Math.min(1, Number(nivel) || 0));
        d.documentElement.style.setProperty('--show-tension', String(reduced() ? 0 : v));
    }

    /* Redoble: sonido (si está activo) y tambores visuales (si no hay movimiento reducido). */
    function drums(activo, segundos) {
        if (activo) {
            sound('drum', { dur: segundos || 3 });
        } else {
            detenerRodillo();
        }
        if (reduced() || !doc()) return;
        var d = doc();
        var el = d.getElementById('showTambores');
        if (!el && !activo) return;
        if (!el) {
            el = crear('show-tambores', 'showTambores', function (nodo) {
                for (var i = 0; i < 5; i++) nodo.appendChild(d.createElement('span'));
                var rotulo = d.createElement('strong');
                rotulo.textContent = '¡Redoble de tambores!';
                nodo.appendChild(rotulo);
            });
        }
        el.classList.toggle('activo', !!activo);
    }

    function cancelCountdown() {
        tokenCuenta++;
        var d = doc();
        var el = d && d.getElementById('showCuenta');
        if (el) el.classList.remove('activo');
    }

    /* Cuenta atrás grande: n, n-1, ..., 1 y «¡YA!». Resuelve true al terminar, false si se canceló. */
    function countdown(n, textoFinal) {
        var token = ++tokenCuenta;
        if (reduced() || !doc()) return Promise.resolve(true);
        var el = crear('show-cuenta', 'showCuenta');
        function paso(i) {
            if (token !== tokenCuenta) return Promise.resolve(false);
            var ultimo = i === 0;
            el.textContent = ultimo ? (textoFinal || '¡YA!') : String(i);
            el.classList.toggle('final', ultimo);
            reiniciarAnimacion(el, 'activo');
            sound('beep', { final: ultimo });
            announce(el.textContent);
            return sleep(ultimo ? 600 : 850).then(function () {
                if (ultimo) {
                    if (token === tokenCuenta) el.classList.remove('activo');
                    return token === tokenCuenta;
                }
                return paso(i - 1);
            });
        }
        return paso(n);
    }

    /* ------------------------------ Pantalla de espera ------------------------------ */

    function el(d, etiqueta, clase, texto) {
        var nodo = d.createElement(etiqueta);
        if (clase) nodo.className = clase;
        if (texto != null) nodo.textContent = texto;
        return nodo;
    }

    /*
     * Intro a pantalla completa antes del sorteo. cfg: { titulo, eyebrow, chips: [{icono, texto}],
     * boton, focoFinal (id del botón que recibe el foco al entrar) }.
     */
    function mountIntro(cfg) {
        var d = doc();
        if (!d || d.getElementById('showIntro')) return;
        cfg = cfg || {};
        var raiz = el(d, 'div', 'show-intro');
        raiz.id = 'showIntro';
        raiz.setAttribute('role', 'dialog');
        raiz.setAttribute('aria-modal', 'true');
        raiz.setAttribute('aria-labelledby', 'showIntroTitulo');

        var deco = el(d, 'div', 'show-intro-deco');
        deco.setAttribute('aria-hidden', 'true');
        for (var i = 0; i < 16; i++) deco.appendChild(d.createElement('span'));
        raiz.appendChild(deco);

        var tarjeta = el(d, 'div', 'show-intro-card');
        tarjeta.appendChild(el(d, 'p', 'show-intro-eyebrow', cfg.eyebrow || '¡Prepárate para el sorteo!'));
        var titulo = el(d, 'h2', 'show-intro-titulo', cfg.titulo || 'Sorteo');
        titulo.id = 'showIntroTitulo';
        tarjeta.appendChild(titulo);

        var chips = el(d, 'ul', 'show-intro-chips');
        (cfg.chips || []).forEach(function (chip) {
            var li = el(d, 'li');
            var icono = el(d, 'i', 'bi ' + chip.icono);
            icono.setAttribute('aria-hidden', 'true');
            li.appendChild(icono);
            li.appendChild(d.createTextNode(' ' + chip.texto));
            chips.appendChild(li);
        });
        tarjeta.appendChild(chips);

        var boton = el(d, 'button', 'show-intro-btn');
        boton.type = 'button';
        boton.id = 'btnIntroEmpezar';
        var estrella = el(d, 'i', 'bi bi-stars');
        estrella.setAttribute('aria-hidden', 'true');
        boton.appendChild(estrella);
        boton.appendChild(d.createTextNode(' ' + (cfg.boton || '¡Entrar al show!')));
        tarjeta.appendChild(boton);
        tarjeta.appendChild(el(d, 'p', 'show-intro-ayuda',
            'Consejo: pulsa «Pantalla completa» y activa «Sonido» antes de empezar. El sonido viene apagado.'));
        raiz.appendChild(tarjeta);

        var pagina = d.querySelector('.show-page');
        if (pagina && 'inert' in pagina) pagina.inert = true;
        d.body.appendChild(raiz);

        var cerrado = false;
        function cerrar() {
            if (cerrado) return;
            cerrado = true;
            d.removeEventListener('keydown', alTeclear);
            if (pagina && 'inert' in pagina) pagina.inert = false;
            raiz.classList.add('saliendo');
            var quitar = function () { if (raiz.parentNode) raiz.parentNode.removeChild(raiz); };
            if (reduced()) quitar(); else global.setTimeout(quitar, 450);
            sound('on');
            announce('Todo listo. Pulsa el botón para iniciar el sorteo.');
            var destino = d.getElementById(cfg.focoFinal || 'btnSpin');
            if (destino && destino.focus) destino.focus();
        }
        function alTeclear(ev) {
            if (ev.key === 'Escape') cerrar();
        }
        boton.addEventListener('click', cerrar);
        d.addEventListener('keydown', alTeclear);
        boton.focus();
    }

    /* ------------------------------ Arranque ------------------------------ */

    /* Modal de resultado: lleva el foco al botón y lo retiene mientras está abierto. */
    var modalAbierto = null;
    function alTeclearModal(ev) {
        if (!modalAbierto || ev.key !== 'Tab') return;
        ev.preventDefault();
        if (modalAbierto.boton && modalAbierto.boton.focus) modalAbierto.boton.focus();
    }
    function openModal(modal, boton) {
        var d = doc();
        if (!modal) return;
        modal.classList.add('show');
        modalAbierto = { modal: modal, boton: boton, previo: d && d.activeElement };
        if (d) d.addEventListener('keydown', alTeclearModal);
        if (boton && boton.focus) boton.focus();
    }
    function closeModal(modal, destino) {
        var d = doc();
        if (modal) modal.classList.remove('show');
        if (d) d.removeEventListener('keydown', alTeclearModal);
        var volver = destino || (modalAbierto && modalAbierto.previo);
        modalAbierto = null;
        if (volver && volver.focus && !volver.disabled) volver.focus();
    }

    function init() {
        var d = doc();
        if (!d || iniciado) return;
        iniciado = true;
        d.documentElement.classList.add('show-activo');
        // El escenario cubre el menú y la barra superior: que el teclado no entre en ellos.
        Array.prototype.forEach.call(d.querySelectorAll('.ds-sidebar, .ds-topbar, .ds-skip'), function (nodo) {
            if ('inert' in nodo) nodo.inert = true;
        });
        var s = d.getElementById('btnSonido');
        if (s) s.addEventListener('click', function () { toggleSound(s); });
        var f = d.getElementById('btnPantallaCompleta');
        if (f) {
            if (!d.fullscreenEnabled) {
                f.hidden = true;
            } else {
                f.addEventListener('click', fullscreen);
                d.addEventListener('fullscreenchange', function () {
                    f.setAttribute('aria-pressed', d.fullscreenElement ? 'true' : 'false');
                });
            }
        }
    }

    global.SorteosShow = {
        init: init,
        sound: sound,
        soundEnabled: soundEnabled,
        toggleSound: toggleSound,
        fullscreen: fullscreen,
        confetti: confetti,
        flash: flash,
        tension: tension,
        drums: drums,
        countdown: countdown,
        cancelCountdown: cancelCountdown,
        mountIntro: mountIntro,
        openModal: openModal,
        closeModal: closeModal,
        announce: announce,
        reduced: reduced,
        sleep: sleep,
        esc: esc
    };
})(window);
