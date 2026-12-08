# Sprint 2 · 4.5 Asistente de configuración

Un dueño nuevo configura su tienda paso a paso, en menos de 15 minutos, sin ayuda externa.
Rama `feat/sprint-2-asistente-config`, creada encima de `feat/sprint-2-panel-del-dia` (PR #34, comparten el Dashboard). Fuente: `docs/Sprint 2 — Avisos al dueño y panel del día.md`.

## Specs
- S1 (H3): "Como dueño nuevo quiero configurar mi tienda en menos de 15 minutos con un asistente paso a paso."
- S2 (H3): "*Dado* una empresa recién creada, *cuando* el dueño sigue los pasos, *entonces* queda con tienda y cuenta bancaria configuradas sin ayuda externa."
- S3 (sección 3): "Configura la tienda sin una guía | Asistente paso a paso, meta de 15 minutos"
- S4 (sección 5): "**Aislamiento (RS-01):** el panel, el canal y el aviso son por empresa; una empresa nunca ve el canal ni los pedidos de otra." Aplicado acá: el asistente solo lee y guarda datos de la empresa de la sesión.
- S5 (diseño del parent, L2): cuatro pasos que reutilizan los formularios y las reglas de validación que ya existen, sin duplicar lógica:
  1. Tienda: datos que hoy se editan en la configuración de la tienda y son necesarios para vender (nombre visible, teléfono o WhatsApp del negocio, dirección de la tienda pública). Obligatorio.
  2. Cuenta bancaria para recibir transferencias (modelo de cuentas bancarias del Sprint 1). Obligatorio.
  3. Horario de atención (Sprint 1). Se puede saltar.
  4. Primer producto: enlace a crear producto. Se completa cuando la empresa tiene al menos un producto; se puede saltar.
  El estado de cada paso se calcula a partir de los datos reales, sin guardar un "paso actual". Así se puede retomar y no hay que migrar nada.
- S6 (diseño del parent, L2): el Dashboard muestra al dueño un aviso "Configurá tu tienda (N de 4)" con enlace al asistente mientras falte algún paso obligatorio. Desaparece cuando los obligatorios están completos. Lo ve solo el dueño.

## Tasks
- T1 [S1-S6] Asistente de configuración (vista, plantilla, URL, cálculo del estado de los pasos, aviso en el Dashboard) con tests. Route: worker. Commit: ver git log. Hecho.

## Log
- L1: Pedido del usuario: "continua" (siguiente tarea del reparto: 4.5 después de 4.4).
- L2: Decisiones del parent: el asistente no reemplaza el onboarding actual, que marca `onboarding_completado` al abrirse. Es una pantalla nueva a la que se llega desde el Dashboard. Los pasos salen de la H3: tienda y cuenta bancaria son obligatorios, horario y primer producto son opcionales.
- L3: Restricciones de coordinación: no tocar `templates/base.html` ni `static/css/styles.css` (tercer agente, diseño), ni `asistente/`, `settings.py` y `requirements.txt` (agente 2, app de WhatsApp). La app nueva no se puede llamar `asistente`: ese nombre es del agente 2. Si se agrega lógica, va en `empresas/` (por ejemplo `empresas/configuracion_inicial.py`). Sin migraciones.
- L4: No se mergea hasta que el dueño termine las pruebas de staging del Sprint 1 y se mergee el #34.
- L5: El worker terminó T1. Tests: 28 de 28 en RED (NoReverseMatch) y después GREEN. `test empresas dashboard` da 383 OK, y `check` y `makemigrations --check` salen limpios. Paso 1 completo = nombre, slug y `telefono_whatsapp`; paso 2 = una cuenta bancaria activa; paso 3 = existen filas de `HorarioAtencion`; paso 4 = al menos un producto. La vista usa `@requiere_rol_dueño`, que ya existía. El parent volvió a correr los 28 tests: OK.
