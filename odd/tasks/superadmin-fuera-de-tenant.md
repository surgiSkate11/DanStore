# El superadmin no entra a las pantallas del negocio

Rama `fix/superadmin-fuera-de-tenant` desde `main` (b545d60).

## Specs
- S1 (reporte del dueño): "ingresé como administrador y en la URL, al cambiar /ventas/crear, se abre la página de crear ventas cuando soy un dueño estoy como el usuario de administrador. ¿Por qué le aparece esa URL? ¿No está incorrecto eso?: https://danstore-9vta.onrender.com/ventas/crear/"
- S2 (decisión del dueño): "Sí, redirigir al panel SaaS". El superadmin (`usuarios.utils.es_superadmin`, `is_superuser`) que abre cualquier pantalla del negocio protegida con `requiere_modulo` o `requiere_rol_dueño` va a `dashboard_saas` y no ve la pantalla. Esto vale para GET y para POST, y no ejecuta nada.
- S3 (regla del proyecto): los datos de una empresa nunca se ven desde otra cuenta. El superadmin administra la plataforma desde el panel SaaS y no opera dentro de una empresa. Es la misma regla que ya aplica `dashboard_tenant` (`dashboard/views.py`, `if es_superadmin(...): return redirect('dashboard_saas')`).
- S4: los dueños y empleados no cambian de comportamiento. Las vistas del panel SaaS (`saas_*`, `dashboard_saas`) siguen funcionando para el superadmin.

## Tasks
- T1 [S1-S4] Redirigir al superadmin en los decoradores de las vistas del negocio, con tests por módulo. Route: worker + parent. Hecho.

## Log
- L1: Reporte y pregunta del dueño (S1). Causa: `requiere_modulo` (`empresas/mixins.py`) deja pasar al superadmin a propósito (un arreglo viejo para que no recibiera PermissionDenied). Hoy no filtra datos porque el superadmin no tiene empresa y `crear_venta` corta antes de guardar, pero es inconsistente y frágil.
- L2: El dueño eligió "Sí, redirigir al panel SaaS (Recomendado)".
- L3: El worker se cortó por tiempo con la suite completa (más de 30 min). El código y 10 tests nuevos quedaron escritos y el parent comprobó que pasan. Verificación independiente (estática): S1-S4 cumplidos; ninguna vista del panel SaaS usa estos decoradores. Bloqueante corregido: `empresas/tests_cuentas.py` todavía esperaba 404 para el superadmin. Se agregaron tests de endpoints AJAX y de `cuenta_bancaria_editar` con pk.
- L4: Suite completa: 1111 tests, 1 fallo (`tests_cuentas`, con la versión vieja del test, ya corregida). Después de corregirlo: `empresas.tests_cuentas` + `tests_superadmin_fuera` dan 47 OK. Se quitó `api_crear_cliente` del test AJAX porque esa vista no tiene URL (código muerto).
