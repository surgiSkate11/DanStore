# Sprint 2 · 4.4 Panel del día

El Dashboard del negocio suma un tablero con los pedidos de hoy por estado y un umbral de poco stock que elige cada negocio.
Rama `feat/sprint-2-panel-del-dia`, worktree `.worktrees/panel-dia`. Fuente: `docs/Sprint 2 — Avisos al dueño y panel del día.md` (H2, sección 4, sección 5 y sección 8).

## Specs
- S1 (H2): "Como dueño quiero ver en una pantalla los pedidos de hoy por estado, las ventas del día y los productos con poco stock."
- S2 (H2): "*Dado* pedidos en varios estados, *cuando* el dueño abre el panel, *entonces* ve las columnas Por pagar, Pagado, En preparación y Listo, solo con pedidos de su empresa."
- S3 (sección 4): "Panel tipo tablero | Columnas Por pagar, Pagado, En preparación, Listo; reutiliza los estados del Sprint 1". Las columnas corresponden a `pendiente_pago`, `pagado`, `en_preparacion` y `listo`.
- S4 (sección 8): "**"Poco stock":** lo elige cada negocio en la configuración de su tienda; empieza en 2 unidades. El Dashboard actual usa 2 fijo (`dashboard/estadisticas.py`, `productos_stock_bajo`) y pasa a leer ese valor."
- S5 (sección 5): "**Aislamiento (RS-01):** el panel, el canal y el aviso son por empresa; una empresa nunca ve el canal ni los pedidos de otra."
- S6 (sección 7): "Pruebas automáticas con el adaptador falso, incluida una prueba de aislamiento entre dos empresas para el panel y el canal."
- S7 (decisión de diseño del parent, L2): el tablero vive en el Dashboard (`dashboard_tenant`), que ya es la vista "¿cómo voy hoy?"; no se crea una pantalla nueva. Cada tarjeta enlaza al panel de pedidos del Sprint 1 (`panel_pedidos`), donde están las acciones. "Ventas del día" ya existe en el Dashboard (KPI "Vendido hoy") y no se duplica.

## Tasks
- T1 [S1-S7] Umbral de poco stock por negocio (campo, migración, formulario de configuración) y tablero de pedidos de hoy en el Dashboard, con tests. Route: worker + parent. Commit: 8dfe0da (+ ajustes de verificación). Hecho.

## Log
- L1: Pedido del usuario: "Arranca cpn el sprint 2". Reparto acordado: este agente hace 4.4 (panel del día) y después 4.5. El agente 2 hace 4.1-4.3 (app `asistente`, `CanalWhatsApp`, aviso) y no toca `dashboard/`. Un agente por worktree.
- L2: Decisión del parent: el tablero va en el Dashboard y no en una pantalla nueva. El Dashboard ya muestra hoy (vendido hoy, por cobrar, stock por agotarse) y el panel de pedidos ya tiene las acciones; así se evita duplicar.
- L3: Restricciones de coordinación: no tocar `templates/base.html` ni `static/css/styles.css` (rediseño de un tercer agente), ni `asistente/` ni `settings.py`/`requirements.txt` (agente 2). La migración de `empresas` usa el siguiente número libre (hoy `0030`). Si el agente 2 también agrega una de `empresas`, se resuelve al mergear.
- L4: Mientras el dueño prueba el Sprint 1 en staging, esta rama no se mergea a `main`.
- L5: El worker implementó T1 y se quedó sin cuota antes de entregar su informe. El parent lo verificó: `test dashboard.tests_panel_dia empresas` dio 257 OK, `makemigrations --check` y `check` limpios, y `node --check` OK. `test dashboard ventas` dio 2 errores en las pruebas de migración del Sprint 1 (NOT NULL en `empresas_empresa.umbral_stock_bajo`): insertan empresas con modelos históricos y Django 4.2 no pone el default en la columna. Se corrigió con `null=True` solo en la base (vacío = 2) y se regeneró la migración 0030. Después: 261 OK, incluidas las dos pruebas.
- L6: `gentle-ai-verify` (Risk item 2) dio S1-S7 cumplidos, sin bloqueos. El tablero coincide con el permiso de `panel_pedidos` en los 14 casos probados. Se aplicaron sus ajustes: el formulario muestra 2 si el umbral está vacío en la base y se agregó `test_la_guarda_coincide_con_el_panel_de_pedidos`. `tests_panel_dia` da 23 OK.
- L7: Se mergeó `origin/main` (56d7ce8: asistente 4.1-4.3 y rediseño base #39) a la rama (eafd96d). Un conflicto, en `empresas/tests.py`: se conservaron las dos clases de pruebas (`UmbralStockBajoConfiguracionTests` y `ColorDeMarcaPorDefectoTests`). `tenant_dashboard.html`, `configuracion_tienda.html` y `analytics.css` mergearon sin conflicto. La migración del umbral pasó de `0030_umbral_stock_bajo` a `0031_umbral_stock_bajo` con dependencia en `0030_color_primario_indigo` (cadena lineal, sin migración de merge; `makemigrations --check` sin cambios). El merge se commiteó con `--no-verify` por autorización del parent: GGA objetaba contenido de `main` («Editor Visual (Live)» en `_sidebar.html`).
- L8: Después de mergear #43 (validación de colores, `empresas` 0031): merge de `origin/main` en esta rama. Hubo un conflicto en `configuracion_tienda` y se conservaron las dos validaciones (primero los colores, después el umbral; ninguna toca la empresa si falla). La migración pasó a `0032_umbral_stock_bajo`, que depende de `0031_color_marca_validador`. `makemigrations --check` sin cambios y `showmigrations` lineal.
