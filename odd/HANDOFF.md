# Traspaso (handoff) — DanStore / Tiendita — 2026-12-21

Documento para que otro agente continúe sin perder contexto. Leer completo antes de tocar nada.
Proyecto: `C:\Users\daybu\Downloads\Tiendita` (Django 4.2 en código, Django **5.2.20** instalado; Python `env\Scripts\python.exe`).
Reglas del dueño (Edwin): responder en español; PowerShell en comandos para él; **nunca hacer push** (él sube; además este entorno NO llega a github.com:443); no leer `.env`, `client_secrets.json`, `credentials.json`; toda migración con su modelo en el mismo commit; filtrar siempre por empresa; sin dependencias nuevas sin preguntar; textos de interfaz en español; antes de "listo", correr las pruebas de la app tocada.

## 1. Cómo trabajamos (ODD)
- Cada trabajo grande tiene su documento en `odd/tasks/<nombre>.md` (Specs con citas literales del dueño, Tasks con commits, Log con decisiones). Leerlo hasta `## Log` antes de seguir.
- Una rama y un worktree por trabajo en `.worktrees/<nombre>` (ignorado por git). Commits en español, convencionales, ≤ ~400 líneas.
- Pruebas primero (RED → GREEN). Correr apps con `..\..\env\Scripts\python.exe manage.py test <apps> --noinput --parallel 4`. Ojo: con `--parallel`, una prueba que falla rompe la corrida con "cannot pickle traceback"; correr app por app para ver la lista completa. Borrar `default_*.sqlite3` que dejan las pruebas.
- El hook de commit **GGA** revisa cada commit (a veces se demora o da "timeout"; reintentar o partir el commit).
- RDD (revisión nativa) está encendida: tras un cambio de riesgo, `gentle_review assess` y, si `reviewDue`, `gentle_review_run` con `baseRef` = SHA completo de 40 caracteres.
- El CI usa PostgreSQL: lo que pasa en SQLite puede fallar allí (largos de `varchar`, etc.). Para reproducir: PostgreSQL 18 instalado en `C:\Program Files\PostgreSQL\18\bin` → `initdb` temporal en `%TEMP%`, puerto 55432, `DATABASE_URL=postgres://postgres:postgres@localhost:55432/tiendita_test`.

## 2. Estado de ramas (local; el dueño las sube)
| Rama | Estado |
| --- | --- |
| `integracion/entrega-final` | Mergeada en main por el dueño (PR #50, #51 sidebar, #52 inicio). Base de todo lo nuevo (`cc4c510`). |
| `feat/referidos` (`.worktrees/referidos`) | R0a, R0b (revisión nativa aprobada), R1a y **R1b hechos** (22 commits, último `b40dabe`; 785 pruebas OK). Documento: `odd/tasks/referidos.md` (L1–L11). Riesgos de R1b: campo extra `CuentaCliente.huella_dispositivo` (clientes 0006); un nivel repetible y otro no repetible con igual evento y cantidad comparten huella (validar en R1a); premios por verificación con `dias_liberacion`>0 se evalúan en el próximo evento o al abrir «Mi cuenta» hasta que exista `procesar_premios` (R3). Pendiente: revisión nativa de R1b (riesgo alto: emisión de premios) antes del PR. |
| `feat/pulido-config` (`.worktrees/config`) | **T1 HECHO** (`e6c4ae0`, `52f2246`, `9fb3fab`; empresas 440, dashboard 234, usuarios 59 OK). **Choque de migraciones:** crea `empresas/0036_horario_confirmado_en` y `feat/referidos` crea `empresas/0036_plantillas_de_correo`; la rama que se mergee segunda debe renumerar su 0036 a 0037 con dependencia en la otra (o `makemigrations --merge`) y correr `makemigrations --check`. Pendiente menor: `datos_tienda` con datos inválidos redirige y se pierde lo escrito. |
| `feat/pulido-compra` (`.worktrees/compra`) | **T2 HECHO** (`17628a5`, `95290a8`; ventas 497, clientes 64, dashboard 234 OK): indicador de cantidad por tarjeta y **pedido solo desde la página (sin WhatsApp)**. `pedido_crear` responde `{numero, url, estado}`. `ventas.pedidos.enlace_whatsapp_pedido` quedó sin uso (borrar si no se retoma). Falta probarlo en un navegador real. |
| `feat/modales-creacion` (`.worktrees/modales`) | T3: solo pruebas escritas (sin commit). Worker retomado. |

| `feat/p2-compra-publica` (`.worktrees/p2-compra-publica`) | **P2 tomado por la sesión 01a26d7c-07c5** (2026-12-21), incluye ubicación (lat/lng + referencia en `DireccionEntrega`, Leaflet en static/vendor, OSM, GPS con `geolocation=(self)`). Sin migraciones en empresas. Debe mergear `feat/pulido-compra` (T2) antes de tocar el checkout de `tienda_publica.html`. |
| `feat/resenas` (`.worktrees/resenas`) | **P3 HECHO** (`f968876`; suite 1692 OK, verificación y revisión nativa aprobadas): app `resenas` (migración 0001), «Mis pedidos» en `/tienda/<slug>/mis-pedidos/`, moderación en `/resenas/`, promedio en la tienda, entrada en el sidebar. P2 debe extender ESA pantalla «Mis pedidos», no crear otra. |
| `feat/textos-interfaz` (`.worktrees/textos`) | Textos breves en el panel (SMTP, pasarelas, superadmin, buscador). Worker en curso; los archivos de otras ramas se repasan al juntar. |

Los workers se colgaban con corridas de pruebas largas: correr SIEMPRE una app por comando con `timeout 900`.
| Documento común de T1–T3: `odd/tasks/pulido-fase.md` (en cada uno de esos worktrees). |

Si un worker murió (cuota), revisar `git status`/`git log` en su worktree y continuar desde ahí; nunca descartar trabajo sin commitear.

## 3. Qué falta (en orden)
1. (HECHO, falta revisión nativa) **R1b** de referidos (ver L9 y L10 en `odd/tasks/referidos.md`): enlace `/tienda/<slug>/r/<codigo>/`, registro SOLO por invitación con verificación de correo, código del referidor en caja (solo cuentas nuevas), eventos (verificación tras `dias_liberacion`, primera compra confirmada en pedido y mostrador, reversa al anular), emisión idempotente con huella `referido:{referidor}:{evento}:{cantidad}:{ciclo}` (decisión del dueño: si cambia la meta es otro logro), límites por mes, programa pausado no emite.
2. Terminar T1, T2, T3 de `pulido-fase.md` y mergear cada rama a su PR.
3. **P2 compra pública** (decidido): con sesión no se piden nombre/teléfono; **direcciones guardadas** (modelo `DireccionEntrega` ligado a `CuentaCliente`, con zona y referencia; elegir o agregar en el checkout); entrega **«Lo antes posible»** por defecto con opción de programar; **«Mis pedidos»** con «Volver a pedir»; estado del pedido que se **actualiza solo** cada 20 s (endpoint JSON por token, sin costo). GPS del repartidor: futuro (requiere app de repartidores).
4. **P3 reseñas**: solo quien recibió el pedido (estado completada), una por pedido, estrellas 1–5 + comentario, se publica al instante y el dueño puede ocultarla; promedio en la tienda. Ligadas a `CuentaCliente` y a la venta.
5. **R2 referidos**: «Mis referidos» (progreso por nivel, enlace + QR con `static/vendor/qrcodejs-1.0.0`) y «Mis premios» (cupones del cliente, canje online aplicado al carrito y QR para el local con el token firmado de `cupones/servicio.py`), avisos en la página y correo de premio (`empresas/correos.py`, plantilla `premio_ganado`).
6. **R3 referidos**: revisión manual de casos `en_revision`, recordatorios (máx. 2) y vencimientos con el comando `procesar_premios` (cron de Hostinger a futuro; mientras tanto ejecución perezosa máx. 1/h), panel de costos y estadísticas, ficha del cliente (a quién refirió, quién lo refirió, progreso, premios), consentimiento para ranking/sorteos.

## 3b. Etapa centrada en el cliente (2026-12-21)
Propuesta: `odd/propuestas/etapa-cliente-mega-sistema.md`. Documento de tareas: `odd/tasks/tiendas-pulidas.md` (en las dos ramas).
- `feat/compra-robusta` (`.worktrees/compra-robusta`, desde integracion): T1 pedido sin duplicados (`clave_envio`), monto declarado vs total, cancelar y reclamo del cliente, QR de pago del negocio; T2 cédula/RUC con dígito verificador; PayPal sandbox/live configurable. Worker en curso.
- `feat/cuenta-cliente` (`.worktrees/cuenta-cliente`, desde feat/referidos): T3 registro libre con código al correo, invitado primero, «Guardar mis datos»; T4 consentimientos, privacidad/términos, descargar y eliminar mis datos. Worker en curso.
- Ubicación con pin (Leaflet + OSM, GPS del navegador, sin autocompletado): ofrecida a la sesión de P2.
- Después: **mega sistema** = plantilla pública con todas las tiendas activadas; el superadmin activa o desactiva cada negocio desde su lista de negocios (registro global de quién y cuándo). Contra entrega con topes, favoritos, comparar.

## 3c. Mega sistema: encargo aprobado por el dueño (2026-12-21), empezar al terminar lo pendiente
- Módulo del superadmin «Mega sistema»: lista de negocios vinculados con buscador y filtros; activador por negocio con registro (quién, cuándo, motivo), solo si tiene módulo Tienda y acceso activo; «vista del cliente» (ver el mega sistema y cada tienda como el comprador, sin pedidos reales); monitoreo (visitas, pedidos, cancelados/rechazados, tiempo de confirmación, reseñas, reclamos abiertos) y alertas (sin horario, sin productos, reclamos sin atender). Sin cobros.
- Cliente: cuenta única gratis por correo enlazada a la `CuentaCliente` de cada negocio en su primera compra; inicio con categorías, cercanía (ubicación de P2), reseñas, abierto/cerrado; carrito de un solo negocio; pagos gratuitos; seguimiento, Mis pedidos, Volver a pedir.
- Diferenciadores a mostrar: precio del local sin recargo, stock real, premios del negocio (cupones, referidos, sorteos), reseñas verificadas, retiro sin costo, pago directo, historial local + en línea.
- Proceso: diagnóstico y plan por fases → aprobación del dueño → fases pequeñas con pruebas.

## 3d. Conocido: pruebas que fallan cerca de medianoche
`dashboard/tests_panel_dia.py` crea pedidos con `timezone.now() - 30 min`; entre 00:00 y ~00:30 (hora local) caen «ayer» y fallan `test_mas_recientes_primero` y `test_empleado_con_modulo_ventas_ve_el_tablero`. No era regresión. **Resuelto** en `integracion/fase-cliente` (`b1438a0`): `PanelDiaBase.setUp` fija `timezone.now` a mediodía.

## 4. Decisiones ya tomadas por el dueño (no volver a preguntar)
- **Eficiencia** (2026-12-21): cero trabajo duplicado; una sola sesión o worker por área y archivo; la integración de ramas la hace una sola sesión, en serie; nada de planes repetidos.
- **Público real de Ecuador**: efectivo y transferencia; casi no se usa PayPal; la gente evita crear cuentas por miedo o falta de práctica → compra como invitado por defecto, cuenta opcional, nada de pasos extra. Se descartó el selector PayPal real/prueba.
- **Solo opciones gratuitas** (2026-12-21): correo en vez de SMS; sin PayPhone ni pasarelas pagas para pedidos; pagos = transferencia o QR del negocio con comprobante, y efectivo. «Si cuesta, se evita.»
- **Registro libre del cliente** (2026-12-21, reemplaza «sin registro libre»): invitado primero y cuenta con código al correo; las cuentas creadas en caja siguen igual.
- **Mega sistema**: decisión del superadmin por negocio; se hace después de pulir las tiendas.
- Clientes de la tienda: **sin registro libre**; la cuenta se crea **sola** al registrar o venderle al cliente en caja (cédula como usuario); la factura trae una **clave temporal** de un solo uso (7 días, cifrada, 5 intentos); en el primer ingreso crea su contraseña; login solo el formulario (sin «pídela en caja»). Recuperación: «Clave temporal nueva» desde la ficha. Doc: `docs/Cuentas de clientes de la tienda.md`.
- Referidos: alta por **invitación (enlace)** y **en caja (código)**; módulo `referidos` del plan, no asignado a planes existentes; máximo 6 niveles; si cambia la meta de un nivel es otro logro.
- Pedido online: **solo desde la página**, sin redirigir a WhatsApp (2026-12-21).
- Tienda: todo lo de la tienda se configura dentro del módulo Tienda online; nada repetido en otras secciones; sin enlaces duplicados a módulos que ya están en el menú.
- Sidebar: se contrae solo (queda abierto el módulo de la página actual), sin animación al cargar.
- QR: librerías JS libres alojadas en `static/vendor/` (html5-qrcode 2.3.8, qrcodejs 1.0.0). Recordatorios: comando para cron (Hostinger a futuro).
- Futuro multinegocio: hoy todo se ata a la tienda por su dirección (`/tienda/<slug>/`, `CuentaCliente` por empresa). Diseñar lo nuevo colgando de `CuentaCliente` para poder pasarlo a un perfil global de comprador con una migración.

## 5. Datos útiles
- Auditoría: `ventas.auditoria.auditar(empresa, usuario, accion, objeto, descripcion, datos)` (nunca claves ni tokens).
- Permisos: `empresas.mixins.requiere_modulo('<modulo>', accion='ver|crear|editar|eliminar')`; módulos en `empresas/modulos.py`.
- Correos: `empresas/correos.enviar_transaccional(clave, destinatario, contexto)` nunca lanza.
- Cupones: `cupones/servicio.py` (`emitir` idempotente por `origen_id`, `canjear_en_caja` atómico, `anular`).
- Cuentas de la tienda: `clientes/cuentas.py`, `clientes/verificacion.py`, `clientes/views_tienda.py`.
- Pedidos: `ventas/pedidos.py` (`crear_pedido_tienda`, `aplicar_accion_pedido`, estados con `en_camino`), `ventas/views_pedidos.py`.
- Menú: `templates/partials/_sidebar.html` + `dashboard/templatetags/menu_lateral.py` (PAGINAS/SUBPAGINAS).

## 5b. Estado al 2026-12-22 (actualizado)
- **Rama integrada: `integracion/fase-cliente`** (worktree `.worktrees/m0`, punta `3e3e961`). Contiene: pulido P1 (config, badge, sin WhatsApp, modales), textos 1 y 2, reseñas P3, referidos R0–R1b + fix de seguridad + R3, cuenta del cliente y LOPDP, compra robusta, hallazgos GGA, P2 (direcciones, Lo antes posible, volver a pedir, estado cada 20 s, mapa Leaflet) y mega sistema F1–F4. Todas las apps probadas OK por separado.
- **En curso:** `feat/referidos-r2` (sesión 07c5: Mis referidos/premios, canje en carrito y QR, correo de premio, visitas de la tienda propia) y `feat/mega-m1` (sesión 44c7: F6 cuenta única, F7 vínculo, F8 derechos; registro global cerrado hasta F8).
- **Después:** conectar el vínculo de F7 en el checkout, F5 cercanía, F9 piloto. Luego pruebas completas y comandos de push para el dueño (él sube; no hay red a GitHub desde aquí).
- **Responsable del tratamiento de datos de la plataforma** (2026-12-22): Danova, mentemaestra.danova@gmail.com, Milagro (Ecuador). Plantillas legales propias sin revisión de abogado (riesgo aceptado por el dueño).

## 5c. Cierre de la etapa (2026-12-23)
`integracion/fase-cliente` en `474d7d3`: 14 apps OK (3211 pruebas), sin migraciones pendientes. Listo para que el dueño haga push y PR contra main. Pendiente: prueba manual en navegador (sobre todo en celular) de checkout, mapa, modales, canje de cupón y /explorar/.
