# Sprint 2 — WhatsApp: canal, adaptador y aviso de pago

Tareas 4.1, 4.2 y 4.3 del Sprint 2 (`docs/Sprint 2 — Avisos al dueño y panel del día.md`, cuya sección 8 es la única fuente de decisiones del dueño). Una rama, un worktree y un PR por tarea, desde `main` actualizado. No se toca `dashboard/`. Las 4.6 y 4.7 van después de que se fusione la 4.1.
Pruebas: `ADMIN_URL=gestion-prueba/ DATABASE_URL=sqlite:///db_pruebas_s2.sqlite3 env/Scripts/python.exe manage.py test --noinput` (en un worktree: `../../env/Scripts/python.exe`).

## Specs

- **S1 (4.1, modelo):** "Modelo `CanalWhatsApp` | `empresa`, `phone_number_id`, `token` (cifrado con el campo de `empresas/fields.py`), `numero_dueno`". "Nace la app `asistente` con el canal de WhatsApp de cada negocio." Tarea: "4.1.0 | App `asistente` y modelo `CanalWhatsApp` con token cifrado (migración) | Datos".
- **S2 (4.2, adaptador):** "`asistente/adaptadores/whatsapp.py` | Cliente de WhatsApp Cloud API para enviar mensajes". "Plantilla de mensaje | Tipo *utilidad*, aprobada por Meta, para el aviso de pedido (fuera de la ventana de 24 horas solo se envían plantillas aprobadas)". "Las pruebas usan un adaptador falso de WhatsApp: no se envían mensajes reales ni se gasta cuota." Tarea: "4.2.0 | Adaptador de WhatsApp (envío) y plantilla de utilidad | Entrega".
- **S3 (4.3, aviso, H1):** "Como dueño quiero un aviso por WhatsApp de cada pedido pagado, para prepararlo a tiempo." "*Dado* un pago confirmado, *cuando* el pedido pasa a `pagado`, *entonces* el dueño recibe el aviso en menos de 1 minuto con productos, total y hora de entrega." "*Dado* un negocio sin canal de WhatsApp configurado, *cuando* se confirma un pago, *entonces* el pedido se confirma igual y el fallo del aviso queda registrado." Tarea: "4.3.0 | Aviso al dueño al confirmar el pago | Entrega".
- **S4 (envío, sección 8):** "**Envío del aviso:** directo con reintento (hasta 3 intentos). Celery y Redis siguen en el Sprint 3."
- **S5 (número de prueba, sección 8):** "El sprint usa el número de prueba de Meta, que solo envía a los números de destino autorizados en la app. La verificación queda para usarlo con clientes reales."
- **S6 (reglas, sección 5):** "**Aislamiento (RS-01):** el panel, el canal y el aviso son por empresa; una empresa nunca ve el canal ni los pedidos de otra." "**Secretos (RS-03):** el token de WhatsApp se guarda cifrado y nunca en el repositorio ni en los registros." "**Dinero:** los totales del aviso usan la misma regla del Sprint 1 (precios sin IVA, IVA sobre subtotal menos descuento; envío y otros gastos sin IVA)." "**Datos personales (LOPDP):** el aviso al dueño lleva solo lo necesario del pedido (productos, total, hora)."
- **S7 (alta, sección 4):** "Alta del número de WhatsApp: con los primeros clientes se hace a mano, junto al dueño."

## Tasks

| ID | Specs | Versión | Rama | Ruta | Estado | Commit / PR |
| --- | --- | --- | --- | --- | --- | --- |
| T1 | S1, S6, S7 | 4.1.0 | `feat/s2-4.1-asistente-canal` | worker, TDD, Risk 1 y 2 (migración, secreto) | hecha | (este commit) |
| T2 | S2, S5, S6 | 4.2.0 | (desde main tras fusionar T1) | worker, TDD, Risk 5 (servicio externo) | pendiente | |
| T3 | S3, S4, S6 | 4.3.0 | (desde main tras fusionar T2) | worker, TDD, Risk 5 | pendiente | |

## Log

- **L1 (pedido del usuario, 2026-12-04):** "Lee la sección 8 de "docs/Sprint 2 — Avisos al dueño y panel del día.md" (ya en main): son las decisiones del dueño y la única fuente. Tus tareas: 4.1 (app asistente y CanalWhatsApp) → 4.2 (adaptador de WhatsApp) → 4.3 (aviso al confirmar el pago). Una rama y un worktree por tarea desde main actualizado; un PR por tarea. No toques dashboard/. Las 4.6 y 4.7 van después de que se mergee tu 4.1."
- **L2 (T1, 4.1.0):** app `asistente` en `INSTALLED_APPS`; modelo `CanalWhatsApp` (`empresa` OneToOne CASCADE como `StorefrontConfig`, `phone_number_id` solo dígitos, `token` `EncryptedTextField`, `numero_dueno` normalizado a dígitos de 8 a 15, `activo`, fechas; migración `asistente` 0001). El token no sale en `__str__`/`repr`; en el admin es de solo escritura (`token_nuevo`, input de contraseña; vacío al editar conserva el actual) y el admin es solo para superusuarios. Acceso único para 4.2/4.3: `CanalWhatsApp.de_empresa(empresa)` (canal activo de esa empresa o None). 21 pruebas; RED por mutación (10 mutaciones, cada prueba falló por su causa). Suite completa 908 OK. El verificador independiente no corrió (cuota agotada). Hallazgo fuera de alcance (no se toca `dashboard/`): el módulo genérico del superadmin (`dashboard/views.py` `saas_listar_registros` y `saas_editar_registro`) muestra y busca en cualquier campo de cualquier modelo, así que mostraría el token descifrado de `CanalWhatsApp` (y ya muestra las llaves de `ConfiguracionSaaS`); tarea para el dueño de `dashboard/`: excluir los `EncryptedTextField` de listas, búsqueda y formularios. Si el descifrado falla, `empresas/fields.py` devuelve el texto cifrado: 4.2 debe tratar un error de autenticación de Meta como fallo registrado, sin mostrar el token.
