# Validar el color de marca en el servidor

El color que el dueño elige en "Mi tienda" se guarda sin validar y se imprime dentro de CSS y JS de la tienda pública. Rama `fix/validar-color-marca` desde `main` (56d7ce8).

## Specs
- S1 (pedido del dueño): "Registra como pendiente la validación del color de marca en el servidor." / "Revisa el almacenamiento desde «Mi tienda» y su utilización en `pedido_publico.html`." / "Garantiza validación y sanitización para evitar inyección CSS."
- S2 (hallazgo del parent): `empresas/views.py:287` guarda `request.POST.get('color_primario')` sin validar. `templates/dashboard/tienda_publica.html:18` lo imprime en `<style>` (`--brand: {{ empresa.color_primario }};`), `:1104` dentro de un string JS, y `templates/base.html:268` en `data-brand-color`. `StorefrontConfig.color_primario` (`empresas/models.py:558`, max_length 20) también llega a la tienda (`tienda_publica.html:1817-1822`, `data.color_primario`).
- S3 (regla): un color válido es exactamente `#` + 6 dígitos hexadecimales (`#RRGGBB`), y se guarda en minúsculas o mayúsculas de forma consistente. Si el valor enviado es inválido, el formulario muestra un error en español y **no cambia** el color guardado. Si viene vacío, se usa `COLOR_MARCA_POR_DEFECTO` (comportamiento actual).
- S4 (defensa en profundidad): en las plantillas que imprimen el color en CSS o JS (incluida `pedido_publico.html` si lo usa), un valor guardado inválido (datos viejos) no puede romper el contexto: se reemplaza por el color por defecto antes de imprimirse.

## Tasks
- T1 [S1-S4] Validador `#RRGGBB` en el modelo y en la vista de "Mi tienda", sanitización al imprimir, tests. Route: worker + parent. Hecho.

## Log
- L1: Pedido del usuario (cierre del Sprint 2): "Propuesta de seguridad del agente 3: Registra como pendiente la validación del color de marca en el servidor. Revisa el almacenamiento desde «Mi tienda» y su utilización en `pedido_publico.html`. Garantiza validación y sanitización para evitar inyección CSS. Determina si corresponde al Sprint 2 o al Sprint 3 según los criterios y dependencias reales."
- L2: Decisión del parent: corresponde al Sprint 2. Es un riesgo de seguridad, chico y sin dependencias.
- L3: Worker 1 cubrió `color_primario` (802 OK). El worker de ampliación escribió los tests en rojo de fondo, cabecera y texto y se quedó sin cuota. El parent implementó: mismo validador en los tres campos, validación en la vista antes de tocar la empresa, filtro `color_seguro:"<defecto>"`, plantillas, vista previa con regex, "Editor visual" y la migración 0031 regenerada con los cinco AlterField. `tests_color_marca` + `tests_interfaz` dan 45 OK.
- L4: `test empresas dashboard ventas tiendita_project --noinput` da 811 OK. `check` limpio y `node --check` OK en los scripts de la tienda pública.
