/*
 * Mega sistema F5: ordenar «Explorar» por cercanía, todo en el navegador del comprador.
 *
 * La página publica la ubicación de cada LOCAL (data-lat / data-lng, dato público del negocio). Al tocar el botón
 * «Ordenar por cercanía» el navegador pide el GPS, calcula la distancia (haversine) y reordena las tarjetas.
 *
 * Privacidad (prueba estructural en megasistema/tests_ubicacion.py):
 *  - el GPS solo se pide DENTRO del clic del botón, nunca al cargar la página;
 *  - la ubicación del comprador vive en variables locales: no se envía a ningún servidor (sin peticiones de red,
 *    sin formularios, sin parámetros de URL), no se guarda (sin almacenamiento ni cookies) y no se escribe en el
 *    documento; solo se muestra la distancia aproximada a cada negocio;
 *  - sin GPS, o si lo niega, la lista se queda como está y se avisa con un mensaje.
 *  - no hay animaciones: el reordenamiento es inmediato (nada que ajustar para prefers-reduced-motion).
 *
 * Los negocios sin ubicación van al final, en su orden original.
 */
(function () {
    'use strict';

    var RADIO_TIERRA_KM = 6371.0088;

    var MENSAJES = {
        sinGps: 'Tu navegador no permite obtener tu ubicación. Te mostramos la lista normal.',
        buscando: 'Buscando tu ubicación…',
        denegado: 'No diste permiso para usar tu ubicación. Te mostramos la lista normal.',
        noDisponible: 'No pudimos determinar tu ubicación. Te mostramos la lista normal.',
        tiempo: 'Tardó demasiado en encontrar tu ubicación. Te mostramos la lista normal.',
        error: 'No pudimos obtener tu ubicación. Te mostramos la lista normal.',
        ordenado: 'Ordenado de más cerca a más lejos.',
        sinNingunaUbicacion: 'Ningún negocio de esta lista tiene ubicación en el mapa: se queda la lista normal.',
        restablecido: 'Volvimos a la lista por nombre.'
    };

    function aRadianes(grados) {
        return grados * Math.PI / 180;
    }

    /** Número dentro de [-limite, limite] a partir de un texto como «-2.170998»; null si no sirve. */
    function coordenada(texto, limite) {
        if (texto === null || texto === undefined) { return null; }
        var limpio = String(texto).trim();
        if (!/^-?[0-9]+(\.[0-9]+)?$/.test(limpio)) { return null; }
        var valor = parseFloat(limpio);
        return isFinite(valor) && Math.abs(valor) <= limite ? valor : null;
    }

    /** Distancia en km entre dos puntos (fórmula del haversine). */
    function distanciaKm(lat1, lng1, lat2, lng2) {
        var dLat = aRadianes(lat2 - lat1);
        var dLng = aRadianes(lng2 - lng1);
        var a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
            Math.cos(aRadianes(lat1)) * Math.cos(aRadianes(lat2)) * Math.sin(dLng / 2) * Math.sin(dLng / 2);
        a = Math.min(1, Math.max(0, a));
        return 2 * RADIO_TIERRA_KM * Math.asin(Math.sqrt(a));
    }

    function tieneUbicacion(negocio) {
        return typeof negocio.lat === 'number' && typeof negocio.lng === 'number' &&
            isFinite(negocio.lat) && isFinite(negocio.lng) &&
            Math.abs(negocio.lat) <= 90 && Math.abs(negocio.lng) <= 180;
    }

    /**
     * Copia de `negocios` ordenada por distancia a (lat, lng). Los que no tienen ubicación valida van al final,
     * en su orden original; los empates también conservan el orden original. No modifica la lista recibida.
     */
    function ordenar(negocios, lat, lng) {
        var con = [];
        var sin = [];
        negocios.forEach(function (negocio, indice) {
            if (tieneUbicacion(negocio)) {
                con.push({ negocio: negocio, indice: indice, km: distanciaKm(lat, lng, negocio.lat, negocio.lng) });
            } else {
                sin.push(negocio);
            }
        });
        con.sort(function (a, b) { return (a.km - b.km) || (a.indice - b.indice); });
        return con.map(function (c) { return c.negocio; }).concat(sin);
    }

    function textoDistancia(km) {
        if (km < 1) { return 'A menos de 1 km de ti'; }
        var redondeado = km < 10 ? Math.round(km * 10) / 10 : Math.round(km);
        return 'A ' + redondeado.toLocaleString('es') + ' km de ti';
    }

    function iniciar(barra) {
        var lista = document.querySelector('[data-cercania-lista]');
        var boton = barra.querySelector('[data-cercania-boton]');
        var restablecer = barra.querySelector('[data-cercania-restablecer]');
        var estado = barra.querySelector('[data-cercania-estado]');
        if (!lista || !boton) { return; }

        var elementos = Array.prototype.slice.call(lista.querySelectorAll('[data-cercania-item]'));
        var originales = elementos.slice();

        function decir(texto) { if (estado) { estado.textContent = texto; } }

        function limpiarDistancias() {
            elementos.forEach(function (elemento) {
                var marca = elemento.querySelector('[data-cercania-distancia]');
                if (marca) { marca.textContent = ''; marca.hidden = true; }
            });
        }

        function negocioDe(elemento) {
            return {
                elemento: elemento,
                lat: coordenada(elemento.getAttribute('data-lat'), 90),
                lng: coordenada(elemento.getAttribute('data-lng'), 180)
            };
        }

        function mostrar(ordenados) {
            ordenados.forEach(function (elemento) { lista.appendChild(elemento); });
        }

        function alObtener(posicion) {
            boton.disabled = false;
            var miLat = posicion.coords.latitude;
            var miLng = posicion.coords.longitude;
            var negocios = originales.map(negocioDe);
            if (!negocios.some(tieneUbicacion)) { decir(MENSAJES.sinNingunaUbicacion); return; }
            limpiarDistancias();
            var ordenados = ordenar(negocios, miLat, miLng);
            mostrar(ordenados.map(function (n) { return n.elemento; }));
            ordenados.forEach(function (negocio) {
                if (!tieneUbicacion(negocio)) { return; }
                var marca = negocio.elemento.querySelector('[data-cercania-distancia]');
                if (marca) {
                    marca.textContent = textoDistancia(distanciaKm(miLat, miLng, negocio.lat, negocio.lng));
                    marca.hidden = false;
                }
            });
            var sinUbicacion = ordenados.filter(function (n) { return !tieneUbicacion(n); }).length;
            decir(MENSAJES.ordenado + (sinUbicacion ? ' Los negocios sin ubicación van al final.' : ''));
            if (restablecer) { restablecer.hidden = false; }
        }

        function alFallar(error) {
            boton.disabled = false;
            if (error && error.code === 1) { decir(MENSAJES.denegado); }
            else if (error && error.code === 2) { decir(MENSAJES.noDisponible); }
            else if (error && error.code === 3) { decir(MENSAJES.tiempo); }
            else { decir(MENSAJES.error); }
        }

        boton.addEventListener('click', function () {
            if (!('geolocation' in navigator) || !navigator.geolocation) { decir(MENSAJES.sinGps); return; }
            decir(MENSAJES.buscando);
            boton.disabled = true;
            navigator.geolocation.getCurrentPosition(alObtener, alFallar,
                { enableHighAccuracy: false, timeout: 15000, maximumAge: 60000 });
        });

        if (restablecer) {
            restablecer.addEventListener('click', function () {
                mostrar(originales);
                limpiarDistancias();
                restablecer.hidden = true;
                decir(MENSAJES.restablecido);
            });
        }

        barra.hidden = false; barra.classList.add('d-flex');   // sin este script el botón no hace nada: por eso nace oculto
    }

    function arrancar() {
        var barras = document.querySelectorAll('[data-cercania-barra]');
        for (var i = 0; i < barras.length; i++) { iniciar(barras[i]); }
    }

    var api = { coordenada: coordenada, distanciaKm: distanciaKm, ordenar: ordenar };
    if (typeof module !== 'undefined' && module.exports) { module.exports = api; }

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', arrancar);
        } else {
            arrancar();
        }
    }
})();
