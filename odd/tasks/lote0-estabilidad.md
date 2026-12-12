# Lote 0 · Estabilidad y seguridad urgente

Corrige la causa probable de "Algo salió mal", el cierre de sesión con 405 y una inyección en los toasts. Rama `fix/lote0-estabilidad` desde `main` (04dc45b).

## Specs
- S1 (sección 10, causa 1 del agente 2): "Crítico, conexión a Neon (settings.py:343-351): Django reutiliza la conexión 10 minutos (conn_max_age=600) sin conn_health_checks. Cuando Neon se duerme, la primera petición falla con 500." Regla: comprobar la conexión antes de reutilizarla (`conn_health_checks=True`).
- S2 (sección 10, causa 2): "logout con 405: el enlace de templates/partials/_topbar.html:82 hace GET, y LogoutView de Django 5 solo acepta POST. La sesión no se cierra." Regla: cerrar sesión con un formulario POST con CSRF, desde todos los lugares que tengan el enlace. Después de cerrar sesión, el usuario llega al login.
- S3 (seguridad, agente 3): "los toasts insertan el texto con innerHTML, y algunos mensajes incluyen nombres que escribe el usuario (el de la empresa, el del cliente). Un nombre con HTML se ejecutaría en el navegador de quien lo vea, incluido el superadmin." Regla: el texto del mensaje de los toasts y del modal de confirmación se inserta como texto, nunca como HTML (`templates/base.html` ~L397-L530).
- S4 (sección 10, causa 3): "gunicorn (Procfile): sin --workers ni --timeout, corre 1 worker con 30 s. Un PDF o un Excel lento deja a todos esperando." Regla: varios procesos y un timeout mayor, sin pasarse de la memoria de Render.
- S5 (sección 10, causa 5): "pasarelas sin timeout: PayPhone, Mercado Pago, Coinbase y Razorpay, y los SDK de Stripe, PayPal y Google Sheets." Regla: toda llamada HTTP externa tiene timeout y su fallo se maneja sin 500.

## Tasks
- T1 [S1-S5] Las cinco correcciones con sus tests. Route: worker (código) + parent (suite completa). Commit: pendiente.

## Log
- L1: El usuario aprobó el plan por lotes: "Sí, empezá con el Lote 0 (Recomendado)". Decisiones del mismo momento: suscripción anual "Solo bloquear" y productos "No por ahora" (sin SKU). Esas son de otros lotes.
- L2: El aviso de WhatsApp de 33 s (causa 4 del agente 2) ya está corregido en `main` (#42).
- L3: Suite completa: 1121 tests con 8 fallos en 2 tests que daban por sentado el enlace GET de logout (`tests_interfaz` esperaba `href` a logout y la página de venta tomaba el primer `</form>`, que ahora es el del menú). Se ajustaron los dos tests al formulario POST; 23 OK.
