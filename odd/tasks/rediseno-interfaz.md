# Rediseño de la interfaz

Fase 2 del rediseño: aplicar la dirección elegida (03 «Marca de cada negocio», con las tablas de la 02) por partes, un PR por parte, cada uno desde `main` actualizado en su propio worktree. Propuesta y tokens en `design/system.md` y `design/rediseno-interfaz/`. Versiones 5.x.

## Specs

- **S1 (objetivo):** "rediseñar la interfaz para que se vea profesional, moderna y consistente en todas las pantallas."
- **S2 (dirección elegida):** dirección 03 «Marca de cada negocio» (`design/rediseno-interfaz/03-marca-del-negocio.html`) con las tablas densas de la 02 para listas largas; el usuario respondió "PERECTO, CONTINUA" a esa recomendación. El acento es `Empresa.color_primario` con respaldo `#4338CA`; si el texto blanco no llega a 4.5:1 sobre el acento, el texto pasa a `#111827`. Tokens: `design/system.md` sección 2.
- **S3 (orden):** "1. Base: templates/base.html y static/css/styles.css (estructura y tokens). 2. Después, pantalla por pantalla." Pantallas de la propuesta: estructura general (menú lateral + barra superior, también en celular de 400 px), dashboard del negocio, crear venta (punto de venta), lista de productos y tienda pública.
- **S4 (lo que le gusta de la referencia):** "menú lateral izquierdo con íconos (hoy la app usa barra superior), buscador arriba y usuario a la derecha, fondo gris claro con tarjetas blancas de bordes suaves, un color de acento fuerte para las acciones principales, categorías como "chips" con ícono, tarjetas de producto con imagen, precio y botones claros, un panel de resumen a la derecha (ideal para la pantalla de crear venta, tipo punto de venta)." "Hay que pulirlo y adaptarlo a una tienda multiempresa: no es una app de comida."
- **S5 (límites):** "No toques dashboard/, templates/dashboard/ ni static/css/analytics.css hasta que se mergee el "panel del día" (Sprint 2, tarea 4.4); después adaptalos a tu sistema. No toques asistente/, settings.py ni requirements.txt." "No cambies lógica, vistas ni modelos: solo plantillas, CSS y JS de interfaz. Si una mejora necesita cambiar lógica, me lo proponés primero." "No agregues dependencias ni frameworks nuevos sin preguntarme (seguimos con Bootstrap 5.3 y Bootstrap Icons)."
- **S6 (calidad):** "Textos de la interfaz en español. Accesible: contraste AA, foco visible, se usa con teclado." "Mobile primero: todo tiene que funcionar a 400 px de ancho."
- **S7 (entrega):** "Antes de cada PR: manage.py test completo en verde y capturas de antes y después de cada pantalla." "No mergees nada: cada PR lo reviso yo." "en tu propio worktree desde main actualizado".

## Tasks

| ID | Specs | Versión | Ruta | Estado | Commit |
| --- | --- | --- | --- | --- | --- |
| T1 | S2, S3, S5, S6, S7 | 5.1.0 | worker, rama `feat/rediseno-base` | en curso | |
| T2 | S3, S4 | 5.2.0 | crear venta (punto de venta) | pendiente | |
| T3 | S3, S4 | 5.3.0 | lista de productos | pendiente | |
| T4 | S3, S4 | 5.4.0 | tienda pública | pendiente | |
| T5 | S3, S5 | 5.5.0 | dashboard del negocio (después del panel del día) | bloqueada: esperar el merge de la tarea 4.4 | |

## Log

- **L1 (pedido original, 2026-12-04):** "Sos el agente de diseño de DanStore (Django 4.2 + Bootstrap 5.3, plantillas en templates/, estáticos en static/). Objetivo: rediseñar la interfaz para que se vea profesional, moderna y consistente en todas las pantallas. Referencia: docs/idea.jpg. Tomala como inspiración, no para copiarla. [...] FASE 1 (ahora): solo propuesta, sin tocar la app. [...] Dame 2 o 3 direcciones visuales y recomendame una. Yo elijo antes de seguir. FASE 2 (solo después de que yo apruebe): aplicar por partes, un PR por parte, en tu propio worktree desde main actualizado: 1. Base: templates/base.html y static/css/styles.css (estructura y tokens). 2. Después, pantalla por pantalla. Reglas: [...]" (las reglas se citan en S3–S7).
- **L2 (fase 1, 5.0.0):** `design/system.md` (lo que existe hoy: sin variables CSS, Bootstrap por defecto, dos fuentes; y la propuesta) y tres direcciones en `design/rediseno-interfaz/`: 01 Mostrador, 02 Sobria, 03 Marca de cada negocio. Recomendada: 03 con las tablas de la 02. `Empresa` ya tiene `color_primario` y `logo`: no hace falta cambiar modelos. `docs/idea.jpg` no está en git.
- **L3 (aprobación, 2026-12-05):** "PERECTO, CONTINUA". Se aplica la recomendación. El panel del día (4.4) no está en `main` (9d9b8d1): `dashboard/` sigue sin tocarse. Fuente: una sola, Plus Jakarta Sans (ya se carga en `base.html`), sin dependencias nuevas.
