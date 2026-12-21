# P3 Reseñas de la tienda online

Rama `feat/resenas` (worktree `.worktrees/resenas`) desde `integracion/entrega-final` (`cc4c510`). Coordinado con la sesión 01a26d78 (ella sigue con referidos, T1–T3 y P2). Sin push ni merge.

## Specs

- S1 (alcance, literal de `odd/HANDOFF.md` §3.4, decisión del dueño): "**P3 reseñas**: solo quien recibió el pedido (estado completada), una por pedido, estrellas 1–5 + comentario, se publica al instante y el dueño puede ocultarla; promedio en la tienda. Ligadas a `CuentaCliente` y a la venta."
- S2 (reglas del dueño, literal de `odd/HANDOFF.md`): "toda migración con su modelo en el mismo commit; filtrar siempre por empresa; sin dependencias nuevas sin preguntar; textos de interfaz en español; antes de "listo", correr las pruebas de la app tocada."
- S3 (futuro, literal de `odd/HANDOFF.md` §4): "Diseñar lo nuevo colgando de `CuentaCliente` para poder pasarlo a un perfil global de comprador con una migración."
- S4 (coordinación, decisión del orquestador): no tocar P2 ni las ramas de la otra sesión; los cambios en `ventas/*.py` se limitan a lo imprescindible (solo lectura si alcanza) para no chocar con P2.

## Tasks

- T1 · S1–S4 · modelo + migración, formulario del cliente (dejar reseña desde «Mis pedidos»/detalle del pedido completado), moderación del dueño (ocultar/mostrar), promedio y listado en la tienda pública, pruebas · worker · commit: pendiente.
- T2 · S1, S2 · verificación independiente (Risk: item 2, permisos de quién puede reseñar y moderar) · verify · commit: —.

## Log

- L1 (pedido): la sesión 01a26d78 ofreció "P2 compra pública y P3 reseñas (sección 3 del HANDOFF), cada uno en su rama nueva desde integracion/entrega-final"; el dueño eligió "Tomo P3 reseñas (recomendado)".
