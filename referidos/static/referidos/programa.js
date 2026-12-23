/* Programa de referidos (R1a): tarjetas de niveles, buscador de productos y vista previa.
   JS liviano y sin librerías: el servidor valida todo; esto solo hace cómoda la pantalla. */
(function () {
    'use strict';

    // Confirmación antes de terminar el programa (funciona también sin el formulario de niveles).
    document.querySelectorAll('button[data-confirmar]').forEach(function (boton) {
        boton.form.addEventListener('submit', function (e) {
            if (e.submitter === boton && !window.confirm(boton.dataset.confirmar)) { e.preventDefault(); }
        });
    });

    var form = document.getElementById('form-programa');
    if (!form) { return; }
    var contenedor = document.getElementById('niveles');
    var plantilla = document.getElementById('plantilla-nivel');
    var botonAgregar = document.getElementById('agregar-nivel');
    var contador = document.getElementById('contador-niveles');
    var maximo = parseInt(form.dataset.max, 10) || 6;
    var temporizadores = new WeakMap();

    function tarjetas() { return Array.prototype.slice.call(contenedor.querySelectorAll('[data-nivel]')); }
    function campo(tarjeta, nombre) { return tarjeta.querySelector('[data-campo="' + nombre + '"]'); }

    function numero(texto) { var n = parseFloat(texto); return isFinite(n) ? n : 0; }
    function sinCeros(n) { return String(parseFloat(n.toFixed(2))); }

    function textoPremio(tarjeta, tipo) {
        var valor = numero(campo(tarjeta, 'valor').value);
        if (tipo === 'descuento_fijo') { return 'un descuento de $' + valor.toFixed(2); }
        if (tipo === 'descuento_pct') { return 'un ' + sinCeros(valor) + '% de descuento'; }
        var partes = [];
        tarjeta.querySelectorAll('[data-fila-producto]').forEach(function (fila) {
            var cantidad = fila.querySelector('[data-campo="cantidad-producto"]');
            if (cantidad) { partes.push((parseInt(cantidad.value, 10) || 1) + ' × ' + fila.dataset.nombre); }
        });
        if (!partes.length) { return 'un premio sorpresa'; }
        return partes.length === 1 ? partes[0] : partes.slice(0, -1).join(', ') + ' y ' + partes[partes.length - 1];
    }

    function vistaPrevia(tarjeta, tipo) {
        var cantidad = parseInt(campo(tarjeta, 'cantidad').value, 10) || 1;
        var dias = parseInt(campo(tarjeta, 'vigencia_dias').value, 10) || 1;
        var compra = campo(tarjeta, 'evento').value === 'primera_compra';
        var amigos = cantidad === 1
            ? '1 amigo ' + (compra ? 'que haga su primera compra' : 'que verifique su cuenta')
            : cantidad + ' amigos ' + (compra ? 'que hagan su primera compra' : 'que verifiquen su cuenta');
        var texto = 'Invita a ' + amigos + ' y gana ' + textoPremio(tarjeta, tipo) + '.';
        if (campo(tarjeta, 'repetible').checked) {
            texto += ' Se repite cada ' + (cantidad === 1 ? 'amigo' : cantidad + ' amigos') + '.';
        }
        return texto + ' Válido por ' + dias + (dias === 1 ? ' día.' : ' días.');
    }

    function actualizar(tarjeta) {
        var tipo = campo(tarjeta, 'tipo_premio').value;
        tarjeta.querySelector('[data-seccion="productos"]').hidden = tipo !== 'productos';
        tarjeta.querySelector('[data-seccion="descuento"]').hidden = tipo === 'productos';
        tarjeta.querySelector('[data-unidad]').textContent = tipo === 'descuento_pct' ? '%' : '$';
        tarjeta.querySelector('[data-texto-previo]').textContent = vistaPrevia(tarjeta, tipo);
    }

    function numerar() {
        var lista = tarjetas();
        lista.forEach(function (tarjeta, i) {
            tarjeta.querySelector('[data-numero]').textContent = i + 1;
            tarjeta.querySelectorAll('[name^="nivel-"]').forEach(function (c) {
                c.name = c.name.replace(/^nivel-[^-]+-/, 'nivel-' + i + '-');
            });
            tarjeta.querySelector('[data-quitar-nivel]').disabled = lista.length <= 1;
            actualizar(tarjeta);
        });
        botonAgregar.disabled = lista.length >= maximo;
        contador.textContent = lista.length + ' de ' + maximo + ' niveles' + (lista.length >= maximo ? ' (máximo)' : '');
    }

    function agregarProducto(tarjeta, producto) {
        var existentes = tarjeta.querySelectorAll('[data-campo="producto"]');
        for (var i = 0; i < existentes.length; i++) {
            if (existentes[i].value === String(producto.id)) { return; }
        }
        var fila = document.createElement('li');
        fila.className = 'list-group-item d-flex align-items-center gap-2';
        fila.setAttribute('data-fila-producto', '');
        fila.dataset.nombre = producto.nombre;
        var id = document.createElement('input');
        id.type = 'hidden'; id.name = 'nivel-0-producto'; id.value = producto.id; id.setAttribute('data-campo', 'producto');
        var nombre = document.createElement('span');
        nombre.className = 'flex-grow-1'; nombre.textContent = producto.nombre;
        if (!producto.disponible) {
            var aviso = document.createElement('span');
            aviso.className = 'badge text-bg-warning ms-1'; aviso.textContent = 'Sin stock';
            nombre.appendChild(aviso);
        }
        var cantidad = document.createElement('input');
        cantidad.type = 'number'; cantidad.min = 1; cantidad.max = 999; cantidad.value = 1;
        cantidad.className = 'form-control form-control-sm'; cantidad.style.width = '5.5rem';
        cantidad.name = 'nivel-0-cantidad-producto'; cantidad.setAttribute('data-campo', 'cantidad-producto');
        cantidad.setAttribute('aria-label', 'Cantidad de ' + producto.nombre);
        var quitar = document.createElement('button');
        quitar.type = 'button'; quitar.className = 'btn btn-sm btn-outline-secondary';
        quitar.setAttribute('data-quitar-producto', ''); quitar.setAttribute('aria-label', 'Quitar ' + producto.nombre);
        quitar.innerHTML = '&times;';
        [id, nombre, cantidad, quitar].forEach(function (nodo) { fila.appendChild(nodo); });
        tarjeta.querySelector('[data-productos]').appendChild(fila);
        numerar();
    }

    function mostrarResultados(tarjeta, resultados, mensaje) {
        var caja = tarjeta.querySelector('[data-resultados]');
        caja.textContent = '';
        if (mensaje) {
            var p = document.createElement('div');
            p.className = 'list-group-item small text-muted'; p.textContent = mensaje;
            caja.appendChild(p);
            return;
        }
        resultados.forEach(function (producto) {
            var boton = document.createElement('button');
            boton.type = 'button'; boton.className = 'list-group-item list-group-item-action small';
            boton.setAttribute('role', 'option');
            boton.textContent = producto.nombre + ' · stock ' + producto.stock + (producto.disponible ? '' : ' (sin stock)');
            boton.addEventListener('click', function () { agregarProducto(tarjeta, producto); });
            caja.appendChild(boton);
        });
    }

    function buscar(tarjeta, texto) {
        fetch(form.dataset.urlBuscar + '?q=' + encodeURIComponent(texto), {
            credentials: 'same-origin',
            headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) {
            if (!r.ok) { throw new Error('http'); }
            return r.json();
        }).then(function (datos) {
            mostrarResultados(tarjeta, datos.resultados, datos.resultados.length ? '' : 'No encontramos productos con ese nombre.');
        }).catch(function () {
            mostrarResultados(tarjeta, [], 'No pudimos buscar ahora. Inténtalo de nuevo.');
        });
    }

    contenedor.addEventListener('input', function (e) {
        var tarjeta = e.target.closest('[data-nivel]');
        if (!tarjeta) { return; }
        if (e.target.matches('[data-buscar]')) {
            window.clearTimeout(temporizadores.get(tarjeta));
            var texto = e.target.value.trim();
            if (!texto) { mostrarResultados(tarjeta, [], ''); return; }
            temporizadores.set(tarjeta, window.setTimeout(function () { buscar(tarjeta, texto); }, 250));
            return;
        }
        actualizar(tarjeta);
    });
    contenedor.addEventListener('change', function (e) {
        var tarjeta = e.target.closest('[data-nivel]');
        if (tarjeta) { actualizar(tarjeta); }
    });
    contenedor.addEventListener('click', function (e) {
        var tarjeta = e.target.closest('[data-nivel]');
        if (!tarjeta) { return; }
        if (e.target.closest('[data-quitar-nivel]') && tarjetas().length > 1) {
            tarjeta.remove(); numerar();
        } else if (e.target.closest('[data-quitar-producto]')) {
            e.target.closest('[data-fila-producto]').remove(); actualizar(tarjeta);
        }
    });
    botonAgregar.addEventListener('click', function () {
        if (tarjetas().length >= maximo) { return; }
        var nueva = document.createElement('div');
        nueva.innerHTML = plantilla.innerHTML;
        contenedor.appendChild(nueva.firstElementChild);
        numerar();
    });

    numerar();
})();
