# Panel de inicio con más vida

Rama `feat/inicio-con-vida` desde `integracion/entrega-final`.

## Specs

- S1: "dale mas vida al panel de inicio para q se vea mas perfecto y agradable visualmente".
- S2 (límites, del mismo pedido): "Evita cambios innecesarios en el diseño actual. Conserva la estructura, los estilos y las funcionalidades existentes." No se cambian datos, cálculos, permisos ni qué secciones ve cada rol (el tablero solo muestra datos de módulos del plan: Lote 3a). Sin enlaces repetidos a módulos que ya están en el menú (pedido anterior del dueño). Textos en español. Respetar prefers-reduced-motion. Responsive con prioridad en celular. Sin librerías nuevas.

## Tasks

- T1 · S1, S2 · mejora visual del inicio del dueño (jerarquía, color, íconos, microinteracciones, estados vacíos amables) con pruebas de que no cambia el contenido · commit: ver L2

## Log

- L1: pedido del dueño del 2026-12-20; specs citadas arriba.
- L2: T1 hecha (S1, S2). Cambios visuales, todos en `static/css/inicio.css` (nuevo) y `templates/dashboard/tenant_dashboard.html`; no se tocó `styles.css`, `base.html`, el menú, datos ni permisos:
  - Encabezado con saludo según la hora ("Buenos días/tardes/noches, nombre"), fecha del día en una etiqueta y fondo suave; el título "Inicio" y "Así va <negocio> hoy" se conservan.
  - KPIs: franja de color arriba, ícono en chip de 44 px con color más legible, cifra grande y pie con la variación; elevación suave al pasar el cursor.
  - Resumen de utilidad con ícono y bordes consistentes; títulos de sección con ícono en chip.
  - Tablero de pedidos: franja de color por estado y columna vacía con ícono ("Sin pedidos").
  - Estados vacíos amables (ícono en círculo + una línea; stock sin alertas explica qué aparecerá) y gráficas con la misma altura (320 px), mismos datos y colores.
  - Entrada suave (subir + aparecer, escalonada) y transiciones solo dentro de `@media (prefers-reduced-motion: no-preference)`.
  - Móvil primero: relleno y cifras compactos en pantallas chicas, objetivos táctiles de 40-44 px y foco visible.
  - Pruebas: `dashboard/tests_inicio_con_vida.py` (6) y `dashboard` completo (224) en verde.
