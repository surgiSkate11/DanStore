# Módulo de Referidos por niveles, con premios canjeables y cupones QR

Rama `feat/referidos` (worktree `.worktrees/referidos`), sobre `integracion/entrega-final` (f8f4c97).
Pedido completo del dueño en L1. Decisiones en L2.

## Specs

- S1 (prioridades): "Prioridad absoluta: que todo funcione sin errores. Luego: flexible para el dueño de empresa, rápido, SIN costo (solo herramientas gratuitas) y seguro. Debe adaptarse a cualquier tipo de negocio."
- S2 (módulo): "Agrega un módulo de referidos activable por plan o como adicional, con los mismos permisos y validaciones de backend que los demás módulos."
- S3 (niveles): "El dueño define cuántos niveles de premio tiene el programa" (máximo 6). Cada nivel: nombre; evento "referido verificó su cuenta" o "referido realizó su primera compra confirmada"; cantidad; premio "uno o varios productos de su catálogo (combo), o descuento fijo o porcentual"; vigencia en días; "Si se gana una sola vez o se repite"; "Límite opcional de premios entregados por mes". "Contadores separados por evento para cada referidor." "Los niveles ganados se acumulan y no se pierden si el dueño cambia las reglas. Guarda una copia de las reglas vigentes al ganar cada premio." "El dueño puede activar, pausar o terminar el programa sin afectar premios ya ganados."
- S4 (configuración): tarjetas por nivel con agregar/quitar, selector de productos con buscador, vista previa, "Validaciones claras (niveles incoherentes, productos eliminados o sin stock), con el sistema de toasts existente", panel con "costo estimado del programa, referidos, premios entregados, canjeados, vencidos y pendientes".
- S5 (registro del referido): "Cada cliente con sesión tiene un enlace único dentro de la tienda de SU empresa, y su QR, con botón para compartir por WhatsApp. El código de referido es único por empresa y se resuelve siempre dentro de esa empresa." "Un referido solo tiene un referidor y no se puede cambiar." "Una persona ya registrada en esa empresa no puede convertirse en referido de otro."
- S6 (eventos): "Cuenta verificada: cuando el referido confirma su cuenta con un código enviado por correo". "Compra: cuando su primera compra queda confirmada. Si se cancela o se rechaza, deja de contar." "Aplica a compra online y a venta presencial si el cliente se identifica en caja". "Una persona cuenta una sola vez por empresa".
- S7 (multiempresa): "La empresa se determina SIEMPRE en el servidor, a partir de la dirección de la tienda". "Referidos, contadores, premios y cupones están siempre ligados a una empresa. Un código o cupón de una empresa nunca funciona en otra."
- S8 (antifraude): verificación obligatoria; "Prohibir auto-referidos y cuentas con datos repetidos (correo, teléfono, dispositivo, datos de entrega)"; "Límites de referidos por día y por usuario, y tope mensual de premios por empresa"; "Los premios por registro se liberan tras un breve plazo de verificación. Los casos sospechosos van a revisión manual del dueño."; "Auditoría de cada referido, premio y canje. Rate limiting en registro, verificación y canje."
- S9 (premios y canje): "Disponible" y "Canjear"; canje (a) en la próxima compra online, aplicado al carrito, o (b) QR en el local; "cupón único, de un solo uso, con vencimiento. El QR contiene un token aleatorio y firmado, sin datos personales ni precios. La validación se hace siempre en el servidor."; canje en caja con cámara y "código corto de respaldo"; "atómico e idempotente: sin doble uso, aunque haya dos cajas a la vez"; descuenta stock y avisa al dueño si falta; estados disponible, canjeado, vencido, anulado; "El sistema de cupones debe ser reutilizable: el dueño también podrá otorgar un cupón manual a un cliente desde su ficha".
- S10 (avisos): correo + aviso en la página al ganar; aviso de progreso; "como máximo 2 recordatorios"; correos sin imágenes, con botón a la página; "Los textos y el diseño de los correos los administra el superadmin"; pantalla "Mis referidos"; "WhatsApp solo si está activo, por costo".
- S11 (integración): referidores y referidos son clientes únicos de la empresa; ficha del cliente con a quién refirió, quién lo refirió, progreso y premios; ranking y sorteos "solo con clientes que dieron su consentimiento".
- S12 (técnica y pruebas): QR gratuito; consultas filtradas por empresa con pruebas de acceso cruzado; conteo y emisión atómicos e idempotentes; pruebas de punta a punta, niveles, antifraude, canje simultáneo, aislamiento, permisos ("el cajero solo puede canjear, no ver ni editar el programa"), "Un fallo de correo nunca debe romper el registro, la compra ni el canje", "Ningún error debe mostrar la pantalla «Algo salió mal» al usuario".

## Tasks

- R0a · S9, S10, S12 · correo verificado con código en la cuenta + plantillas de correo del superadmin · commit: 21c469f, 77330ef
- R0b · S9, S12 · módulo Cupones: cupón genérico, token firmado + código corto, canje en caja atómico, cupón manual desde la ficha · commit: pendiente
- R1 · S2-S7 · programa y niveles (configuración del dueño), código y enlace de referido, registro por invitación y alta en caja con código, eventos y emisión idempotente con copia de reglas · commit: pendiente
- R2 · S9, S10 · Mis referidos / Mis premios, canje online al carrito y QR en el local, avisos en la página y correo de premio · commit: pendiente
- R3 · S8, S10, S11 · antifraude completo, recordatorios y vencimientos (`procesar_premios`), panel de costos, ficha del cliente, consentimiento · commit: pendiente

## Log

- L1: pedido completo del dueño del 2026-12-19 («Módulo de Referidos por niveles, con premios canjeables y cupones QR»), en la conversación; specs citadas arriba.
- L2 (decisiones del dueño, 2026-12-19): alta del referido por las dos vías ("podemos hacer q funcionen ambas formas"): caja con código del referidor y registro SOLO por invitación con verificación por correo; QR con librerías JS libres alojadas en static (qrcodejs MIT, html5-qrcode Apache-2.0); recordatorios con un comando `procesar_premios` para cron (futuro hosting Hostinger) y respaldo perezoso al usar el sistema mientras siga en Render; subir la integración antes de empezar.
- L3: el push de integracion/entrega-final falló por red (sin conexión a github.com:443 desde este entorno); lo sube el dueño.
- L4: R0a hecha (21c469f plantillas de correo; 77330ef verificación del correo con código y página Mi cuenta). `clientes` + `empresas.tests_correos_transaccionales`: 85 pruebas OK; el chequeo de carrera por correo repetido devuelve «duplicado» en vez de 500.
