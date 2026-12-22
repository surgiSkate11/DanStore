# Mega sistema M1/F1: activador con registro

Rama `feat/mega-m1` (worktree `.worktrees/mega-m1`) desde `integracion/fase-cliente` (`1451ca2`). Asignada por la sesión coordinadora 01a26d78. Plan de referencia: `odd/propuestas/mega-sistema-plan.md` (§2.2, §2.3, §3 F1, §3.1 y «Respuestas del dueño»). Sin push ni merge.

## Specs

- S1 (encargo literal de la sesión coordinadora): "Alcance SOLO F1: app nueva megasistema (categorías cortas controladas por el superadmin, perfil del negocio en el mega, registro global de cambios quién/cuándo/motivo), pantalla /saas/mega/ con buscador y filtros, activar/desactivar solo superadmin y solo POST con motivo; BLOQUEA la activación si falta horario, productos o ubicación (si aún no hay ubicación del negocio, toma solo horario y productos y dejá la ubicación para F5) mostrando un toast general «Falta completar datos del negocio para activarlo» y la lista de faltantes en la ficha; directorio apagado (piloto cerrado)."
- S2 (archivos, literal): "Archivos propios: megasistema/**, templates/megasistema/**, una línea en tiendita_project/urls.py y una entrada en el sidebar del superadmin (dashboard/templatetags/menu_lateral.py / templates/partials/_sidebar.html). No toques empresas/clientes/ventas ni tienda_publica.html (P2 trabaja ahí)." Excepción técnica avisada a la coordinadora: una línea en `INSTALLED_APPS` de `tiendita_project/settings.py` para registrar la app.
- S3 (forma de trabajo, literal): "TDD, pruebas por app, commits en español, sin push."
- S4 (decisiones del dueño, literal del plan): "Quién activa un negocio: **solo el superadmin** (sin «quiero aparecer» del negocio)." · "Categorías: lista corta controlada por el superadmin." · "D2 faltantes: **bloquear la activación** si falta horario, productos o ubicación, mostrando un toast general del sistema («Falta completar datos del negocio para activarlo»); la lista de lo que falta se ve en la ficha del negocio." · "D4: el superadmin ve solo conteos y tiempos, sin datos personales." · "D5: **piloto cerrado** (directorio apagado hasta que el dueño lo abra)."
- S5 (reglas del proyecto): datos de un negocio nunca visibles para otro; textos en español; sin dependencias nuevas; migración con su modelo en el mismo commit; compatible con PostgreSQL.

## Tasks

- T1 · S1–S5 · modelos (CategoriaMega, AjustesMega con publico=False, FichaMega, CambioMega solo-agregar) + migración + servicio activacion.cambiar + vistas /saas/mega/ (lista con buscador y filtros, ficha con faltantes, POST activar/desactivar con motivo, historial) + menú + pruebas · worker · commit: pendiente.
- T2 · verificación independiente (Risk: item 2, solo superadmin) · verify · OK sin bloqueantes, solo por lectura (L3).

## Log

- L1 (asignación de la sesión 01a26d78, correlación 0e0e8ae74d5846219576761064bb1a37): ver S1–S3 literales. El dueño había indicado a esta sesión tomar la fase cuando llegara («continua»).
- L2: La coordinadora aprobó la línea 'megasistema' en INSTALLED_APPS (correlación b6b470b59f6f42c6a4ab6bd1ce429bf6).
- L3: Worker: 57 pruebas; luego se cerró que el panel genérico pudiera activar sin registro o alterar CambioMega (ContextVar escritura_del_servicio + QuerySet propios), 74 pruebas. Verificación independiente (solo lectura, sin .env): puntos 1–5 OK; observaciones: también bloquea si tienda_abierta es falso (no pedido literalmente), la categoría no pide motivo, carrera de doble POST en ficha nueva, _base_manager evade el bloqueo (sin camino de usuario). Hallazgo corregido inline: dígito unicode («²») en ?categoria daba 500 → isascii()+isdigit(), con pruebas RED→GREEN (76 OK). Suite completa OK.
