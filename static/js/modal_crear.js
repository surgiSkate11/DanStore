/* «Nuevo producto» y «Nuevo cliente» en un modal dentro de su lista (Pulido T3, S4).
   El formulario es el de la propia vista (crear_producto / crear_cliente) pedida por AJAX: un solo formulario.
   - En la lista, los enlaces [data-modal-crear] abren el modal; desde otras páginas llevan a la lista con ?nuevo=1.
   - Sin JavaScript (o si algo falla) el href sigue llevando a la página completa. */
(function () {
    'use strict';

    var modalEl = null;
    var instancia = null;

    function toast(mensaje, tipo) {
        if (typeof showDjangoToast === 'function') showDjangoToast(mensaje, tipo || 'error');
    }

    function csrf() {
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function cuerpo() { return modalEl.querySelector('[data-modal-cuerpo]'); }

    function abrir() {
        instancia = bootstrap.Modal.getOrCreateInstance(modalEl);
        instancia.show();
        cargarFormulario();
    }

    function cargarFormulario() {
        var destino = cuerpo();
        destino.innerHTML = '<div class="text-center text-muted py-5" role="status"><span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Cargando…</div>';
        fetch(modalEl.dataset.urlFormulario, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' })
            .then(function (resp) {
                // Sesión vencida u otra redirección: se va a la página completa.
                if (resp.redirected) { window.location.href = modalEl.dataset.urlFormulario; return null; }
                if (!resp.ok) return leerRespuestaJSON(resp); // avisa con un toast y lanza el error
                return resp.text();
            })
            .then(function (html) {
                if (html === null) return;
                destino.innerHTML = html;
                prepararFormulario(destino.querySelector('form'));
            })
            .catch(function (error) {
                if (instancia) instancia.hide();
                if (!error || !error.yaAvisado) toast('No se pudo abrir el formulario. Revisa tu conexión e intenta de nuevo.');
            });
    }

    // El formulario de cliente cambia su texto y largo según Cédula/RUC (la función la llama el propio radio).
    if (typeof window.actualizarValidacionDocumento !== 'function') {
        window.actualizarValidacionDocumento = function () {
            var entrada = document.getElementById('id_ruc_cedula');
            var etiqueta = document.getElementById('labelDocumento');
            if (!entrada || !etiqueta) return;
            var radio = document.querySelector('input[name="tipo_identificacion"]:checked');
            var esRuc = radio && radio.value === 'ruc';
            entrada.setAttribute('maxlength', esRuc ? '13' : '10');
            entrada.setAttribute('placeholder', esRuc ? 'Ej: 0999999999001' : 'Ej: 0999999999');
            etiqueta.innerHTML = (esRuc ? 'Número de RUC' : 'Número de Cédula') + ' <span class="text-danger">*</span>';
            if (!esRuc && entrada.value.length > 10) entrada.value = entrada.value.substring(0, 10);
        };
    }

    function prepararFormulario(form) {
        if (!form) return;
        form.setAttribute('novalidate', '');
        window.actualizarValidacionDocumento();
        // Los campos de la página completa traen su estilo de Bootstrap; aquí los selects también lo necesitan.
        form.querySelectorAll('select').forEach(function (s) { s.classList.add('form-select'); });
        var primero = form.querySelector('input:not([type=hidden]):not([type=radio]):not([type=file]), textarea, select');
        if (primero) setTimeout(function () { primero.focus(); }, 150);
        form.addEventListener('submit', enviar);
        form.addEventListener('input', function (e) { limpiarError(e.target); });
    }

    function limpiarError(campo) {
        if (!campo || !campo.classList) return;
        campo.classList.remove('is-invalid');
        var aviso = campo.closest('[data-campo-error]') || (campo.parentElement && campo.parentElement.querySelector(':scope > .js-error-campo'));
        if (aviso && aviso.classList.contains('js-error-campo')) aviso.remove();
    }

    function limpiarErrores(form) {
        form.querySelectorAll('.js-error-campo').forEach(function (n) { n.remove(); });
        form.querySelectorAll('.is-invalid').forEach(function (n) { n.classList.remove('is-invalid'); });
    }

    function aviso(texto) {
        var div = document.createElement('div');
        div.className = 'invalid-feedback d-block fw-bold mt-1 js-error-campo';
        div.setAttribute('role', 'alert');
        div.innerHTML = '<i class="bi bi-exclamation-circle" aria-hidden="true"></i> ';
        div.appendChild(document.createTextNode(texto));
        return div;
    }

    // Muestra cada error junto a su campo; los que no tienen campo van arriba del formulario.
    function mostrarErrores(form, errores) {
        limpiarErrores(form);
        var primero = null;
        Object.keys(errores).forEach(function (nombre) {
            var texto = errores[nombre].join(' ');
            var campo = form.querySelector('[name="' + nombre + '"]');
            if (!campo) {
                form.insertBefore(aviso(texto), form.firstChild);
                return;
            }
            campo.classList.add('is-invalid');
            var ancla = campo.closest('.input-group, .custom-file-upload') || campo;
            if (campo.type === 'radio') ancla = campo.closest('.d-flex.justify-content-between') || campo;
            ancla.insertAdjacentElement('afterend', aviso(texto));
            if (!primero && campo.type !== 'radio') primero = campo;
        });
        if (primero) primero.focus();
    }

    function enviar(e) {
        e.preventDefault();
        var form = e.target;
        if (form.dataset.enviando === 'true') return;
        var boton = form.querySelector('button[type=submit]');
        var textoBoton = boton ? boton.innerHTML : '';
        form.dataset.enviando = 'true';
        if (boton) {
            boton.disabled = true;
            boton.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true"></span> Guardando...';
        }
        fetch(modalEl.dataset.urlFormulario, {
            method: 'POST',
            headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest' },
            body: new FormData(form), // multipart: incluye la imagen del producto
            credentials: 'same-origin'
        })
            .then(function (resp) {
                if (resp.status === 400) {
                    return resp.clone().json().then(function (d) { return d; }, function () { return null; }).then(function (d) {
                        if (d && d.errores) {
                            mostrarErrores(form, d.errores);
                            toast('Revisa los campos marcados en rojo.', 'warning');
                            return null;
                        }
                        return leerRespuestaJSON(resp);
                    });
                }
                return leerRespuestaJSON(resp);
            })
            .then(function (datos) {
                if (!datos || !datos.ok) return;
                if (instancia) instancia.hide();
                // El aviso de éxito lo deja el servidor en la sesión y sale como toast al recargar la lista
                // (la recarga conserva la URL, o sea los filtros activos).
                window.location.reload();
            })
            .catch(function (error) {
                if (!error || !error.yaAvisado) toast('No se pudo guardar. Revisa tu conexión e intenta de nuevo.');
            })
            .finally(function () {
                form.dataset.enviando = 'false';
                if (boton && boton.isConnected) { boton.disabled = false; boton.innerHTML = textoBoton; }
            });
    }

    document.addEventListener('click', function (e) {
        var enlace = e.target.closest ? e.target.closest('[data-modal-crear]') : null;
        if (!enlace || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        var recurso = enlace.dataset.modalCrear;
        if (modalEl && modalEl.dataset.recurso === recurso) {
            e.preventDefault();
            // En pantallas chicas el menú es un panel: se cierra para ver el modal.
            var menu = document.getElementById('ds-menu');
            if (menu && menu.classList.contains('show')) bootstrap.Offcanvas.getOrCreateInstance(menu).hide();
            abrir();
        } else if (enlace.dataset.nuevoUrl) {
            e.preventDefault();
            window.location.href = enlace.dataset.nuevoUrl;
        }
    });

    document.addEventListener('DOMContentLoaded', function () {
        modalEl = document.getElementById('modalCrearRecurso');
        if (!modalEl) return;
        modalEl.addEventListener('hidden.bs.modal', function () { cuerpo().innerHTML = ''; });
        // Desde otra página: la lista se abre con ?nuevo=1 y el modal sale solo.
        var params = new URLSearchParams(window.location.search);
        if (params.get('nuevo') === '1') {
            params.delete('nuevo');
            var resto = params.toString();
            window.history.replaceState(null, '', window.location.pathname + (resto ? '?' + resto : '') + window.location.hash);
            abrir();
        }
    });
})();
