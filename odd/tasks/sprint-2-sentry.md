# Sprint 2 · 4.6 Sentry y registro de seguridad (RS-14)

Rama `feat/sprint-2-sentry` desde `main` (56d7ce8). Fuente: `docs/Sprint 2 — Avisos al dueño y panel del día.md`.

## Specs
- S1 (sección 4): "Registro de seguridad (RS-14) | Logins fallidos, rutas trampa y errores enviados a Sentry"
- S2 (sección 5): "**Registro (RS-14):** los intentos fallidos y los errores quedan registrados y avisados."
- S3 (sección 8): "**`sentry-sdk`:** aprobado. Se fija su versión en `requirements.txt`."
- S4 (sección 5): "**Secretos (RS-03):** el token de WhatsApp se guarda cifrado y nunca en el repositorio ni en los registros." y "**Datos personales (LOPDP)**". Aplicado acá: nada de lo que se envía a Sentry lleva contraseñas, tokens, cookies, cabeceras `Authorization`, cédulas, teléfonos ni correos (`send_default_pii=False` y un filtro `before_send`).
- S5 (diseño del parent): sin `SENTRY_DSN` en el entorno no se inicializa Sentry y la app funciona igual (local, tests, CI). Las variables nuevas se documentan donde el proyecto ya documenta las suyas.

## Tasks
- T1 [S1-S5] Integración de Sentry, filtro de datos sensibles y registro de logins fallidos, rutas trampa y errores. Route: worker + parent. Hecho.

## Log
- L1: Pedido del usuario: "hazlo tu mismo" (la 4.6 pasa del agente 2 al agente 1).
- L2: Versión disponible de `sentry-sdk` al 2026-12-07: 3.0.2. La IP del cliente sale de `tiendita_project.utils.obtener_ip_cliente` (AGENTS.md); no leer `X-Forwarded-For` a mano.
- L3: El worker se cortó a los 30 min con una suite colgada, que el parent cortó: dos suites en paralelo comparten la base de pruebas y quedaban esperando confirmación. Desde ahora las suites corren una por vez y con `--noinput`. Se reutilizó lo que ya había: `ruta_trampa` (`usuarios/views.py:40`) ya registra en el logger `seguridad`. Lo nuevo es el registro de logins fallidos (`usuarios/signals.py`, con la huella sha256 del usuario y la IP de `obtener_ip_cliente`), el filtro `before_send` (`tiendita_project/sentry.py`) y la configuración en settings sin DSN = sin Sentry.
- L4: Suite completa con `--noinput`: 1002 OK. `check` sin problemas, `makemigrations --check` sin cambios y `pip-audit` sin vulnerabilidades (sentry-sdk 3.0.2).
