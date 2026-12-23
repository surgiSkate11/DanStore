/*
 * Mapa de la dirección de entrega (P2 T5, S8).
 *
 * Pin movible con Leaflet (alojado en /static/vendor/leaflet-1.9.4/) sobre mosaicos de OpenStreetMap, y botón
 * «Usar mi ubicación» con el GPS del navegador. Escribe latitud y longitud (6 decimales) en las dos entradas que
 * indica el bloque con data-mapa-direccion (data-lat / data-lng = ids de las entradas).
 *
 * Lo que NO hace, a propósito: no busca direcciones ni sugiere resultados al escribir (el servicio público de
 * búsqueda de OpenStreetMap no lo permite para esto), no envía nada a ningún servidor y no pide el GPS al cargar
 * la página, solo al tocar el botón. Si Leaflet no cargó, el bloque queda oculto y el formulario sigue funcionando con la dirección escrita.
 */
(function () {
    'use strict';

    // Vista inicial cuando no hay coordenadas guardadas: Guayaquil (la tienda no guarda su propia ubicación).
    var CENTRO_POR_DEFECTO = [-2.170998, -79.922359];
    var ZOOM_POR_DEFECTO = 12;
    var ZOOM_CON_PIN = 17;
    var MOSAICOS = 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png';
    var ATRIBUCION = '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">© OpenStreetMap contributors</a>';

    var MENSAJES = {
        sinGps: 'Tu navegador no permite obtener la ubicación. Márcala en el mapa o escribe las coordenadas.',
        buscando: 'Buscando tu ubicación…',
        listo: 'Ubicación marcada. Puedes mover el pin para ajustarla.',
        marcada: 'Ubicación marcada.',
        quitada: 'Ubicación quitada. La dirección se guardará sin ubicación en el mapa.',
        denegado: 'No diste permiso para usar tu ubicación. Puedes marcarla en el mapa o escribir las coordenadas.',
        noDisponible: 'No pudimos determinar tu ubicación. Márcala en el mapa o escribe las coordenadas.',
        tiempo: 'Tardó demasiado en encontrar tu ubicación. Inténtalo de nuevo o márcala en el mapa.',
        error: 'No pudimos obtener tu ubicación. Márcala en el mapa o escribe las coordenadas.'
    };

    function numero(texto) {
        var valor = parseFloat(String(texto).trim().replace(',', '.'));
        return isFinite(valor) ? valor : null;
    }

    function coordenadaValida(lat, lng) {
        return lat !== null && lng !== null && Math.abs(lat) <= 90 && Math.abs(lng) <= 180;
    }

    function seis(valor) {
        return valor.toFixed(6);
    }

    function avisar(entrada) {
        entrada.dispatchEvent(new Event('input', { bubbles: true }));
        entrada.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function iniciar(bloque) {
        var entradaLat = document.getElementById(bloque.getAttribute('data-lat'));
        var entradaLng = document.getElementById(bloque.getAttribute('data-lng'));
        var lienzo = bloque.querySelector('.mapa-lienzo');
        var estado = bloque.querySelector('[data-mapa-estado]');
        var botonGps = bloque.querySelector('[data-mapa-gps]');
        var botonQuitar = bloque.querySelector('[data-mapa-quitar]');
        if (!entradaLat || !entradaLng || !lienzo) { return; }

        var mapa = null;
        var pin = null;

        function decir(texto) { if (estado) { estado.textContent = texto; } }

        function escribir(lat, lng) {
            entradaLat.value = seis(lat);
            entradaLng.value = seis(lng);
            avisar(entradaLat);
            avisar(entradaLng);
        }

        function ponerPin(lat, lng) {
            if (!pin) {
                pin = L.marker([lat, lng], { draggable: true, keyboard: true, title: 'Arrastra el pin para ajustar la ubicación', alt: 'Ubicación de la dirección' });
                pin.on('dragend', function () {
                    var p = pin.getLatLng().wrap();
                    escribir(p.lat, p.lng);
                    decir(MENSAJES.listo);
                });
                pin.addTo(mapa);
            } else {
                pin.setLatLng([lat, lng]);
            }
        }

        function marcar(lat, lng, acercar) {
            ponerPin(lat, lng);
            escribir(lat, lng);
            if (acercar) { mapa.setView([lat, lng], Math.max(mapa.getZoom(), ZOOM_CON_PIN)); }
        }

        function desdeLasEntradas() {
            var lat = numero(entradaLat.value);
            var lng = numero(entradaLng.value);
            return coordenadaValida(lat, lng) ? [lat, lng] : null;
        }

        function crearMapa() {
            if (mapa) { mapa.invalidateSize(); return; }
            var guardada = desdeLasEntradas();
            // El control de zoom de Leaflet viene en inglés: se crea con los textos en español.
            mapa = L.map(lienzo, { scrollWheelZoom: false, zoomControl: false }).setView(
                guardada || CENTRO_POR_DEFECTO, guardada ? ZOOM_CON_PIN : ZOOM_POR_DEFECTO);
            L.control.zoom({ zoomInTitle: 'Acercar', zoomOutTitle: 'Alejar' }).addTo(mapa);
            L.tileLayer(MOSAICOS, {
                maxZoom: 19,
                subdomains: 'abc',
                attribution: ATRIBUCION,
                // Las condiciones de uso de los mosaicos de OSM piden un Referer; la política del sitio es same-origin.
                referrerPolicy: 'strict-origin-when-cross-origin'
            }).addTo(mapa);
            if (guardada) { ponerPin(guardada[0], guardada[1]); }

            mapa.on('click', function (evento) {
                var p = evento.latlng.wrap();
                marcar(p.lat, p.lng, false);
                decir(MENSAJES.marcada);
            });

            // Entrada manual: si se escriben coordenadas válidas, el pin las sigue.
            function seguirEntradas() {
                var punto = desdeLasEntradas();
                if (punto) { ponerPin(punto[0], punto[1]); mapa.setView(punto, Math.max(mapa.getZoom(), ZOOM_CON_PIN)); }
            }
            entradaLat.addEventListener('change', seguirEntradas);
            entradaLng.addEventListener('change', seguirEntradas);
        }

        // El bloque puede estar dentro de algo oculto (el checkout): el mapa se crea cuando ya tiene tamaño.
        function cuandoSeVea() {
            if (lienzo.offsetWidth > 0) { crearMapa(); return true; }
            return false;
        }

        if (botonGps) {
            botonGps.addEventListener('click', function () {
                if (!('geolocation' in navigator) || !navigator.geolocation) { decir(MENSAJES.sinGps); return; }
                crearMapa();
                decir(MENSAJES.buscando);
                botonGps.disabled = true;
                navigator.geolocation.getCurrentPosition(function (posicion) {
                    botonGps.disabled = false;
                    marcar(posicion.coords.latitude, posicion.coords.longitude, true);
                    decir(MENSAJES.listo);
                }, function (error) {
                    botonGps.disabled = false;
                    if (error && error.code === 1) { decir(MENSAJES.denegado); }
                    else if (error && error.code === 2) { decir(MENSAJES.noDisponible); }
                    else if (error && error.code === 3) { decir(MENSAJES.tiempo); }
                    else { decir(MENSAJES.error); }
                }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
            });
        }

        if (botonQuitar) {
            botonQuitar.addEventListener('click', function () {
                entradaLat.value = '';
                entradaLng.value = '';
                avisar(entradaLat);
                avisar(entradaLng);
                if (pin) { pin.remove(); pin = null; }
                if (mapa) { mapa.setView(CENTRO_POR_DEFECTO, ZOOM_POR_DEFECTO); }
                decir(MENSAJES.quitada);
            });
        }

        bloque.hidden = false;
        if (!cuandoSeVea()) {
            if (typeof ResizeObserver === 'function') {
                var vigilante = new ResizeObserver(function () {
                    if (lienzo.offsetWidth > 0) { crearMapa(); }
                });
                vigilante.observe(lienzo);
            } else {
                window.addEventListener('load', cuandoSeVea);
                document.addEventListener('click', function () { window.setTimeout(cuandoSeVea, 50); });
            }
        }
    }

    function arrancar() {
        // Sin Leaflet (bloqueado, sin red local, navegador viejo): todo queda oculto y se usa la entrada manual.
        if (typeof window.L === 'undefined' || typeof window.L.map !== 'function') { return; }
        var bloques = document.querySelectorAll('[data-mapa-direccion]');
        for (var i = 0; i < bloques.length; i++) {
            try { iniciar(bloques[i]); } catch (error) { bloques[i].hidden = true; }
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', arrancar);
    } else {
        arrancar();
    }
})();
