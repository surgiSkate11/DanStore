# Lote 3 (b) — Suscripción anual bloqueada, cancelación y pagos inmutables

Rama `fix/lote3-suscripcion-inmutable` desde `main` (04dc45b). Un PR, sin fusionar. Diagnóstico: `odd/diagnostico/agente-2-backend.md`, sección 7 (7.1–7.4). No se tocan `templates/base.html`, `templates/partials/*`, `static/css/styles.css`, `static/js/*`, `tiendita_project/settings.py` ni `Procfile`.

## Specs

- **S1:** "Sección 7, decisión del dueño "Solo bloquear": una suscripción anual vigente no puede pasar a mensual a mitad de periodo. Mostrá el toast "Este plan se definió como anual y no puede cambiarse a mensual." y lo único permitido es cancelarla. La protección va en el modelo (clean/save), no solo en la interfaz, e incluye el admin de Django y el CRUD genérico del panel SaaS."
- **S2 (cancelar):** respuesta del usuario: "incluye la opcion de cancelar con un form para confirmr la accion , usmos un form para confirmaar ya q es una accion importante, usa el mismo estilo q en el resto del sistma". Supuesto del padre (opción recomendada, sin elegir explícitamente): cancelar = no renovar; la empresa conserva el acceso hasta `fecha_vencimiento` y después se bloquea; una suscripción cancelada no se puede renovar.
- **S3:** "Proponé además qué otros datos deben ser inmutables (facturas emitidas, pagos aprobados) y aplicalo." Parte de este punto (lo de ventas va en el punto c): `PagoSuscripcion` confirmado y `ComprobantePagoSuscripcion` aprobado o rechazado no cambian sus campos de negocio ni se borran (diagnóstico 7.2 y 7.4).

## Tasks

| ID | Specs | Versión | Ruta | Estado | Commit |
| --- | --- | --- | --- | --- | --- |
| T1 | S1–S3 | 5.2.0 | worker → inline, TDD, Risk 1 y 2 (migración, cobro) | hecho | este commit |

## Log

- **L1 (pedido del usuario, 2026-12-11):** "b) Sección 7, decisión del dueño "Solo bloquear": una suscripción anual vigente no puede pasar a mensual a mitad de periodo. Mostrá el toast "Este plan se definió como anual y no puede cambiarse a mensual." y lo único permitido es cancelarla. La protección va en el modelo (clean/save), no solo en la interfaz, e incluye el admin de Django y el CRUD genérico del panel SaaS. Proponé además qué otros datos deben ser inmutables (facturas emitidas, pagos aprobados) y aplicalo."
- **L2 (respuesta del usuario sobre cancelar, 2026-12-12):** "incluye la opcion de cancelar con un form para confirmr la accion , usmos un form para confirmaar ya q es una accion importante, usa el mismo estilo q en el resto del sistma". No eligió el significado; se aplica la opción recomendada "No renovar: usa hasta el vencimiento".
- 2026-12-13: los workers se cortaron (cuota y capacidad); cerrado inline. empresas+dashboard: 443 pruebas OK, sin migraciones pendientes. Pendiente: verificación independiente.
- 2026-12-14: verificación independiente: D1 (alto: un pago mensual pasaba una anual vigente a mensual vía renovar) corregido en el modelo y antes de cobrar (pasarelas, transferencia, aprobación); D2 evidencia del archivo inmutable; D3 la suscripción se bloquea antes de revisar la cancelación; D4 orden de chequeos. D5/D6 anotados. empresas+dashboard: 448 OK.
