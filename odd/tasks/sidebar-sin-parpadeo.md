# Sidebar sin parpadeo al navegar

Rama `fix/sidebar-sin-parpadeo` desde `integracion/entrega-final`.

## Specs

- S1: "al desplegar un módulo (por ejemplo, Productos) y navegar hacia otras opciones como Inicio o Reportes, se produce un efecto visual extraño: las opciones de Productos se ocultan momentáneamente y vuelven a aparecer, como si el menú se recargara." "Analiza la causa y aplica la solución más adecuada para conseguir una navegación fluida, estable y sin efectos visuales innecesarios."
- S2 (decisión del padre entre las dos alternativas del dueño): "Contraerlo automáticamente: que al seleccionar otra sección, el módulo se cierre sin provocar parpadeos, recargas visuales ni comportamientos inesperados." Al cargar cada página queda abierto SOLO el grupo de la página actual (el que marca el servidor con `grupo_abierto`), sin animación en la carga; el usuario puede abrir o cerrar grupos con animación suave durante la página; ese estado manual no se arrastra a la página siguiente.
- S3: "Evita cambios innecesarios en el diseño actual. Conserva la estructura, los estilos y las funcionalidades existentes." "Evita parpadeos, parpadeos de contenido o renderizados innecesarios." "Asegúrate de que el estado de los módulos desplegables se gestione correctamente durante la navegación." "Verifica que el comportamiento sea consistente en todas las opciones del menú." Se conservan los 3 estados del menú (abierto, solo íconos, oculto) guardados en localStorage, la accesibilidad con teclado y prefers-reduced-motion.

## Tasks

- T1 · S1-S3 · diagnosticar la causa y corregirla con pruebas · commit: COMMIT_PENDIENTE

## Log

- L1: pedido del dueño del 2026-12-20 (sidebar del propietario); specs citadas arriba.
- L2 (causa, S1): el HTML del servidor ya era correcto (solo el grupo activo abierto; las pruebas de servidor pasaron en verde antes de tocar nada). El parpadeo venía de `static/js/interfaz.js`: `iniciarGrupos` leía `localStorage['ds.menu.grupos']` (`leerGrupos`, línea 169 original) y llamaba `reaplicar(false)` (línea 192 original) en `DOMContentLoaded` (el script es `defer`), así que un grupo que el usuario dejó abierto (Productos) llegaba cerrado/`hidden` en el primer pintado de Inicio o Reportes y se volvía a abrir después. Además, `.ds-grupo__cuerpo` tiene `transition: grid-template-rows 200ms` (`static/css/styles.css:459`) sin ninguna salvaguarda en la carga, de modo que ese cambio de `data-abierto` se veía como una animación de apertura.
- L3 (arreglo, S2/S3): `interfaz.js` ya no guarda ni lee el estado por grupo (se quitan `CLAVE_GRUPOS`, `leerGrupos`, `guardados` y el `reaplicar(false)` inicial); `grupoAbierto(activo, filtrando)`. Abrir/cerrar a mano sigue animado y no pasa a la página siguiente. `templates/base.html` pone `ds-sin-animacion` en `<html>` desde el `<head>` (antes del CSS; respaldo de 1500 ms) e `interfaz.js` la quita tras dos `requestAnimationFrame`; `styles.css` (final del archivo) anula las transiciones del menú mientras exista la clase. Se conservan los 3 estados (`ds.menu`), teclado y `prefers-reduced-motion`. Pruebas: `dashboard/tests_sidebar_sin_parpadeo.py` (nuevo) y ajustes en `dashboard/tests_menu_lateral.py`. Nota: las claves `ds.menu.grupos` que ya existan en navegadores quedan sin uso (inofensivas).

