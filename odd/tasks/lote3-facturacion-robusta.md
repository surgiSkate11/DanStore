# Lote 3 (c) — Facturación robusta y auditoría

Rama `fix/lote3-facturacion-robusta` desde `main` (04dc45b). Un PR, sin fusionar. Diagnóstico: `odd/diagnostico/agente-2-backend.md`, sección 1 (1.1–1.5) y la parte de ventas de 7.4. No se tocan `templates/base.html`, `templates/partials/*`, `static/css/styles.css`, `static/js/*`, `tiendita_project/settings.py` ni `Procfile`.

## Specs

- **S1:** "c) Sección 1: facturación robusta (atomic, validaciones explícitas, sin datos a medias), registro de auditoría de las operaciones críticas y tests de los casos de fallo."
- **S2 (1.1):** no se edita una venta `anulada` ni un pedido ya cobrado; `metodo_pago` se valida contra sus opciones; `full_clean()` antes de guardar.
- **S3 (1.2):** anular una venta de mostrador: POST con confirmación, pasa a `anulada`, devuelve el stock una sola vez, en una transacción.
- **S4 (1.3):** registro de auditoría de las operaciones críticas (crear, editar y anular ventas; acciones del panel de pedidos), en la misma transacción.
- **S5 (1.4, 1.5, 7.4):** facturas emitidas inmutables: `numero_factura`, `empresa`, `cliente`, `porcentaje_iva`; ventas y detalles no se borran desde el CRUD genérico ni desde el admin.

## Tasks

| ID | Specs | Versión | Ruta | Estado | Commit |
| --- | --- | --- | --- | --- | --- |
| T1 | S1–S5 | 5.3.0 | worker, TDD, Risk 1 (datos de ventas y stock) | hecho | este commit |

## Log

- **L1 (pedido del usuario, 2026-12-11):** "c) Sección 1: facturación robusta (atomic, validaciones explícitas, sin datos a medias), registro de auditoría de las operaciones críticas y tests de los casos de fallo. No toques: templates/base.html, templates/partials/*, static/css/styles.css ni static/js/* (los tocamos el agente 1 y el agente 3), tiendita_project/settings.py ni Procfile (Lote 0 del agente 1). ... Corré la suite completa una sola vez, con --noinput, antes de cada PR."
- 2026-12-13: los workers se cortaron por cuota; cerrado inline. `manage.py test ventas`: 436 pruebas, 1 falla en la prueba vieja que esperaba editar ventas desde el CRUD genérico; se actualizó a la regla S5 (solo lectura). Pendiente: suite completa y verificación independiente.
- 2026-12-13: verificación independiente: S1–S5 cumplidos, sin bloqueadores. Avisos 1–4 corregidos (auditoría del pedido de la tienda, borrado masivo bloqueado salvo Sheets, venta anulada de solo lectura en el admin, el CRUD genérico no crea ventas). La sincronización de Sheets ya no borra facturas del sistema. ventas+productos+dashboard: 609 OK.
