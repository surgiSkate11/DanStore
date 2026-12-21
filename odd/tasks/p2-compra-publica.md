# P2 — Compra pública

Rama `feat/p2-compra-publica` desde `integracion/entrega-final` (`cc4c510`), worktree `.worktrees/p2-compra-publica`.
Fuente de las specs: `odd/HANDOFF.md` sección 3, punto 3 (decisión del dueño), y sección 4. Coordinado con la sesión 01a26d78: esta sesión toma P2; P3 no.

## Specs
- S1: "con sesión no se piden nombre/teléfono" (checkout de la tienda pública con `CuentaCliente` logueada).
- S2: "**direcciones guardadas** (modelo `DireccionEntrega` ligado a `CuentaCliente`, con zona y referencia; elegir o agregar en el checkout)".
- S3: "entrega **«Lo antes posible»** por defecto con opción de programar".
- S4: "**«Mis pedidos»** con «Volver a pedir»".
- S5: "estado del pedido que se **actualiza solo** cada 20 s (endpoint JSON por token, sin costo)".
- S6 (fuera de alcance): "GPS del repartidor: futuro (requiere app de repartidores)".
- S7 (reglas del dueño, HANDOFF §4 y AGENTS.md): pedido "**solo desde la página**, sin redirigir a WhatsApp"; "Diseñar lo nuevo colgando de `CuentaCliente` para poder pasarlo a un perfil global de comprador con una migración"; filtrar siempre por empresa; toda migración con su modelo en el mismo commit; sin dependencias nuevas; textos en español.

## Tasks
- T1 [S2, S7] Modelo `DireccionEntrega` + migración + admin mínimo; gestión desde «Mi cuenta» (agregar, editar, borrar, predeterminada). Ruta: worker. Commit: fae0e47
- T2 [S1, S2, S3, S7] Checkout con sesión: sin nombre/teléfono, elegir o agregar dirección, «Lo antes posible» por defecto u horario programado (guardado en el pedido). Sin sesión, el checkout sigue igual. Ruta: worker. Commit: —
- T3 [S4] «Mis pedidos» del cliente (solo los suyos, de esa empresa) con «Volver a pedir» (rellena el carrito con lo disponible y avisa lo que ya no está). Ruta: worker. Commit: —
- T4 [S5] Endpoint JSON del estado del pedido por token + refresco automático cada 20 s en la página de seguimiento. Ruta: worker. Commit: —

## Log
- L1 (2026-12-21, dueño vía ask_user_choice): "Tomar P2 (compra pública)" — la sesión 01a26d78 ofreció P2 y P3; el dueño eligió solo P2.
- L2: Riesgo de conflicto: `feat/pulido-compra` (T2 de pulido-fase) tiene cambios sin commit en `ventas/pedidos.py`, `ventas/views_pedidos.py` y `templates/dashboard/tienda_publica.html`. P2 no toca esa rama; el conflicto se resuelve al integrar.
- L3 (2026-12-21, sesión 01a26d78, coordinación): "empezá P2 por modelos/servidor (DireccionEntrega en CuentaCliente, 'Lo antes posible', Mis pedidos, endpoint JSON de estado por token) y cuando T2 tenga commit en feat/pulido-compra, hacé merge de esa rama en la tuya antes de tocar el checkout del template." También: T2 "QUITA todo pedido por WhatsApp ... la respuesta JSON ya no trae whatsapp_url". Decisión: T1, T3 (servidor) y T4 ahora, sin tocar `templates/dashboard/tienda_publica.html`, `ventas/pedidos.py` ni `ventas/views_pedidos.py`; T2 y el llenado del carrito de «Volver a pedir» después del merge de `feat/pulido-compra`.
