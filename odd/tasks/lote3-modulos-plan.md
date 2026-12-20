# Lote 3 (a) — Módulos según el plan de la empresa

Rama `fix/lote3-modulos-plan` desde `main` (04dc45b). Un PR, sin fusionar. Diagnóstico: `odd/diagnostico/agente-2-backend.md`, sección 2 (2.1–2.4). No se tocan `templates/base.html`, `templates/partials/*`, `static/css/styles.css`, `static/js/*`, `tiendita_project/settings.py` ni `Procfile`.

## Specs

- **S1:** "Sección 2: módulos según el plan de la empresa, validados en el backend (vistas, URLs, endpoints AJAX y exportaciones) y ocultos en el menú. Una empresa sin el módulo recibe un aviso claro, no un 500."
- **S2 (2.1):** el dueño no puede usar un módulo que el plan de su empresa no incluye (hoy `empresas/mixins.py:85-86` lo deja pasar siempre).
- **S3 (2.2):** los módulos de un empleado son los de su cargo que además estén en el plan, en el backend y en el menú (`usuarios/context_processors.py`).
- **S4 (2.3):** sin el módulo `tienda` en el plan, la tienda pública y el pedido público no reciben pedidos (aviso, no 500).
- **S5 (2.4):** el aviso dice que el plan no incluye el módulo; en AJAX responde JSON 403 con el mensaje.

## Tasks

| ID | Specs | Versión | Ruta | Estado | Commit |
| --- | --- | --- | --- | --- | --- |
| T1 | S1–S5 | 5.1.0 | worker → inline, TDD, Risk 2 (permisos) | hecho | este commit |

## Log

- **L1 (pedido del usuario, 2026-12-11):** "2) Después implementá, cada punto en su rama desde main, con su PR y sus tests, sin mergear: a) Sección 2: módulos según el plan de la empresa, validados en el backend (vistas, URLs, endpoints AJAX y exportaciones) y ocultos en el menú. Una empresa sin el módulo recibe un aviso claro, no un 500. ... No toques: templates/base.html, templates/partials/*, static/css/styles.css ni static/js/* (los tocamos el agente 1 y el agente 3), tiendita_project/settings.py ni Procfile (Lote 0 del agente 1). ... Corré la suite completa una sola vez, con --noinput, antes de cada PR."
- 2026-12-13: los workers se cortaron (cuota y capacidad); cerrado inline. Decisión del dueño: "Migración que conserva lo actual" → `usuarios/0012` crea los 7 módulos y los agrega a todos los planes (repetible, no borra). Suite completa secuencial: 1135 pruebas, 6 fallas de pruebas viejas que armaban la empresa sin plan; se les dio plan completo (`dar_plan_completo`) y la de "sin permiso de eliminar" pasó a un empleado con cargo de solo ver. Pendiente: verificación independiente.
- Decisión del dueño (2026-12-13): la Tienda online pasa a ser un módulo completo y separado (rama feat/modulo-tienda-online, después de esta).
- 2026-12-14: verificación independiente: S1–S5 cumplidos. Corregidos defecto 1 (el tablero mostraba cifras de módulos fuera del plan) y 3 (menú con códigos en mayúscula); defecto 2 aceptado: la tienda pública no expone el motivo. empresas 326 OK, dashboard+usuarios 179 OK.
