# P3 Reseñas de la tienda online

Rama `feat/resenas` (worktree `.worktrees/resenas`) desde `integracion/entrega-final` (`cc4c510`). Coordinado con la sesión 01a26d78 (ella sigue con referidos, T1–T3 y P2). Sin push ni merge.

## Specs

- S1 (alcance, literal de `odd/HANDOFF.md` §3.4, decisión del dueño): "**P3 reseñas**: solo quien recibió el pedido (estado completada), una por pedido, estrellas 1–5 + comentario, se publica al instante y el dueño puede ocultarla; promedio en la tienda. Ligadas a `CuentaCliente` y a la venta."
- S2 (reglas del dueño, literal de `odd/HANDOFF.md`): "toda migración con su modelo en el mismo commit; filtrar siempre por empresa; sin dependencias nuevas sin preguntar; textos de interfaz en español; antes de "listo", correr las pruebas de la app tocada."
- S3 (futuro, literal de `odd/HANDOFF.md` §4): "Diseñar lo nuevo colgando de `CuentaCliente` para poder pasarlo a un perfil global de comprador con una migración."
- S4 (coordinación, decisión del orquestador): no tocar P2 ni las ramas de la otra sesión; los cambios en `ventas/*.py` se limitan a lo imprescindible (solo lectura si alcanza) para no chocar con P2.

## Tasks

- T1 · S1–S4 · modelo + migración, formulario del cliente (dejar reseña desde «Mis pedidos»/detalle del pedido completado), moderación del dueño (ocultar/mostrar), promedio y listado en la tienda pública, pruebas · worker · commit: f968876.
- T2 · S1, S2 · verificación independiente (Risk: item 2, permisos de quién puede reseñar y moderar) · verify · OK sin bloqueantes (L2).

## Log

- L1 (pedido): la sesión 01a26d78 ofreció "P2 compra pública y P3 reseñas (sección 3 del HANDOFF), cada uno en su rama nueva desde integracion/entrega-final"; el dueño eligió "Tomo P3 reseñas (recomendado)".
- L2: Worker (2 corridas por límite de uso): app nueva `resenas`, «Mis pedidos» nuevo en la tienda, moderación en /resenas/ con requiere_modulo('tienda','editar'), promedio por templatetag en tienda_publica.html (sin tocar dashboard/views.py). 52 pruebas OK; apps vecinas en verde; suite completa OK (1692). Verificación independiente: S1–S4 cumplen. Advisories: la rama IntegrityError de carrera no tiene prueba; motivo_para_no_resenar no mira el canal; si una venta reseñada pasa a anulada la reseña sigue visible. Decisiones abiertas para el dueño: comentario opcional; CASCADE al borrar la cuenta. No probado en PostgreSQL.
- L3: Commit f968876. Revisión nativa RDD (risk + reliability) aprobada y cerrada (lineage review-a23543cb92f5d619). Hallazgos informativos: reseña visible si la venta pasa a anulada; «Mis pedidos» sin paginación; rama de carrera IntegrityError sin prueba. Avisado a la sesión 01a26d78 (también define «Mis pedidos» en P2).
