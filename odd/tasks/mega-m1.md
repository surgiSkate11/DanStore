# Mega sistema M1/F1: activador con registro

Rama `feat/mega-m1` (worktree `.worktrees/mega-m1`) desde `integracion/fase-cliente` (`1451ca2`). Asignada por la sesión coordinadora 01a26d78. Plan de referencia: `odd/propuestas/mega-sistema-plan.md` (§2.2, §2.3, §3 F1, §3.1 y «Respuestas del dueño»). Sin push ni merge.

## Specs

- S1 (encargo literal de la sesión coordinadora): "Alcance SOLO F1: app nueva megasistema (categorías cortas controladas por el superadmin, perfil del negocio en el mega, registro global de cambios quién/cuándo/motivo), pantalla /saas/mega/ con buscador y filtros, activar/desactivar solo superadmin y solo POST con motivo; BLOQUEA la activación si falta horario, productos o ubicación (si aún no hay ubicación del negocio, toma solo horario y productos y dejá la ubicación para F5) mostrando un toast general «Falta completar datos del negocio para activarlo» y la lista de faltantes en la ficha; directorio apagado (piloto cerrado)."
- S2 (archivos, literal): "Archivos propios: megasistema/**, templates/megasistema/**, una línea en tiendita_project/urls.py y una entrada en el sidebar del superadmin (dashboard/templatetags/menu_lateral.py / templates/partials/_sidebar.html). No toques empresas/clientes/ventas ni tienda_publica.html (P2 trabaja ahí)." Excepción técnica avisada a la coordinadora: una línea en `INSTALLED_APPS` de `tiendita_project/settings.py` para registrar la app.
- S3 (forma de trabajo, literal): "TDD, pruebas por app, commits en español, sin push."
- S4 (decisiones del dueño, literal del plan): "Quién activa un negocio: **solo el superadmin** (sin «quiero aparecer» del negocio)." · "Categorías: lista corta controlada por el superadmin." · "D2 faltantes: **bloquear la activación** si falta horario, productos o ubicación, mostrando un toast general del sistema («Falta completar datos del negocio para activarlo»); la lista de lo que falta se ve en la ficha del negocio." · "D4: el superadmin ve solo conteos y tiempos, sin datos personales." · "D5: **piloto cerrado** (directorio apagado hasta que el dueño lo abra)."
- S5 (reglas del proyecto): datos de un negocio nunca visibles para otro; textos en español; sin dependencias nuevas; migración con su modelo en el mismo commit; compatible con PostgreSQL.

- S6 (literal, sesión coordinadora, correlación 5d4bc8c193e943e3a27207f3a445b6b0): "El bloqueo extra por tienda_abierta se queda. Siguiente, en la MISMA rama feat/mega-m1 (yo la integro después): (1) cerrá las dos carreras (doble POST en ficha nueva y guardar_categoria) con select_for_update/get_or_create + IntegrityError → toast, con prueba;"
- S7 (literal): "(2) F2 directorio público apagado (piloto cerrado: solo superadmin lo ve hasta que se abra) con categorías, ficha, abierto/cerrado, promedio de reseñas (app resenas, solo lectura) y enlace a /tienda/<slug>/;"
- S8 (literal): "(3) F3 vista del cliente del superadmin (no crea pedidos). Mismas reglas: solo megasistema/** y templates/megasistema/** salvo líneas mínimas de urls/sidebar; no toques tienda_publica.html ni empresas/clientes/ventas."

- S9 (literal, sesión coordinadora, correlación a7ead0fb53bb4e9185d34ed0d33fdd66): "(1) el POST del superadmin para abrir/cerrar el directorio (AjustesMega.publico) con motivo y registro en el historial;"
- S10 (literal): "(2) F4 monitoreo y alertas: por negocio y total, solo conteos y tiempos (visitas con 1 escritura por sesión y día sin IP, pedidos, cancelados/rechazados, tiempo de confirmación, reseñas, reclamos abiertos de compra-robusta) y alertas (sin horario, sin productos, reclamos sin atender) que aparecen y desaparecen al corregir. Mismas reglas: solo megasistema/** + líneas mínimas; si necesitás un campo en ventas (confirmado_en), avisame antes."

## Tasks

- T1 · S1–S5 · modelos (CategoriaMega, AjustesMega con publico=False, FichaMega, CambioMega solo-agregar) + migración + servicio activacion.cambiar + vistas /saas/mega/ (lista con buscador y filtros, ficha con faltantes, POST activar/desactivar con motivo, historial) + menú + pruebas · worker · commit: 0449148.
- T2 · verificación independiente (Risk: item 2, solo superadmin) · verify · OK sin bloqueantes, solo por lectura (L3).

- T3 · S6 · cerrar carreras (doble POST en ficha nueva y guardar_categoria) · worker · commit: d0ba178.
- T4 · S7 · F2 directorio público apagado · worker · commit: 86084fd.
- T5 · S8 · F3 vista del cliente del superadmin · worker · commit: c29bd9d.
- T6 · S9 · abrir/cerrar el directorio con motivo y registro · worker · commit: 62a6ad0.
- T7 · S10 · F4 monitoreo y alertas · worker · commit: 26e7b2c + ver L11.

## Log

- L1 (asignación de la sesión 01a26d78, correlación 0e0e8ae74d5846219576761064bb1a37): ver S1–S3 literales. El dueño había indicado a esta sesión tomar la fase cuando llegara («continua»).
- L2: La coordinadora aprobó la línea 'megasistema' en INSTALLED_APPS (correlación b6b470b59f6f42c6a4ab6bd1ce429bf6).
- L3: Worker: 57 pruebas; luego se cerró que el panel genérico pudiera activar sin registro o alterar CambioMega (ContextVar escritura_del_servicio + QuerySet propios), 74 pruebas. Verificación independiente (solo lectura, sin .env): puntos 1–5 OK; observaciones: también bloquea si tienda_abierta es falso (no pedido literalmente), la categoría no pide motivo, carrera de doble POST en ficha nueva, _base_manager evade el bloqueo (sin camino de usuario). Hallazgo corregido inline: dígito unicode («²») en ?categoria daba 500 → isascii()+isdigit(), con pruebas RED→GREEN (76 OK). Suite completa OK.
- L4: Coordinadora: M1 aprobado, se mantiene el bloqueo por tienda_abierta; asigna T3–T5 en la misma rama, un commit por tarea.
- L5: T3 commit d0ba178; merge de integracion/fase-cliente (25b4fa8). F2 (T4): /explorar/, /explorar/c/<slug>/, /explorar/n/<slug>/ con 404 para todos salvo superadmin mientras el directorio esté cerrado; visibles() con paridad con tienda_abierta; «Horario no disponible» sin horario confirmado; reseñas vía resenas.servicio.resumen. El POST para abrir/cerrar el directorio queda fuera de F2. 136 pruebas de megasistema OK.
- L6: F3 (T5): /saas/mega/vista-cliente/ solo superadmin y solo GET; el directorio se dibuja en el servidor (sin marcos de /explorar/, que sigue en X-Frame-Options DENY) y la tienda va en un iframe sandbox vacío (sin formularios ni JS: no se pueden hacer pedidos). Se descartó enmarcar /explorar/ porque el marco sandbox no recibe la sesión del superadmin y con el directorio cerrado mostraría 404. 165 pruebas de megasistema OK.
- L7: F3 commit c29bd9d. Revisión nativa de F2+F3 (base 25b4fa8, risk+reliability) aprobada y cerrada (lineage review-b4ef518415848473). Hallazgos corregidos: el aviso decía que la tienda carga sin la sesión del superadmin (el navegador sí la envía; la garantía es el sandbox) y ?categoria con NUL podía dar 500 en PostgreSQL (isprintable). 167 pruebas de megasistema OK.
- L8: F2+F3 integrados en integracion/fase-cliente (2605dae); merge de esa punta en feat/mega-m1 antes de T6.
- L9: T6: activacion.cambiar_directorio con motivo obligatorio y select_for_update; CambioMega ampliado con abrir_directorio/cerrar_directorio (empresa null; migración 0002, accion max_length 20); AjustesMega.publico solo cambia desde el servicio; POST /saas/mega/directorio/ solo superadmin. 200 pruebas de megasistema OK.
- L10: T6 commit 62a6ad0. F4 (T7): VisitaDia (migración 0003) solo en /explorar/n/<slug>/, 1 escritura por sesión/día/negocio, sin IP ni sesión nueva, sin superadmin; las visitas de /tienda/<slug>/ requieren llamar a megasistema.visitas.registrar desde dashboard tienda_publica (fuera de alcance, para la coordinadora). Tiempo de confirmación derivado de RegistroAuditoria (pedido_creado → pedido_confirmar_pago/pedido_aceptar_efectivo), sin campo nuevo en ventas. Alertas: sin horario, sin productos, reclamos abiertos > 48 h. /saas/mega/monitoreo/ y /saas/mega/alertas/. 246 pruebas de megasistema OK en SQLite y en PostgreSQL 18.
- L11: F4 commit 26e7b2c. Revisión nativa de T6+F4 (base 2605dae, risk+reliability) aprobada y cerrada (lineage review-6f7dda3331664b91). Corregido: ?dias= con miles de dígitos daba 500 (límite de int() en Python 3.11) → largo máximo 3; la pantalla de monitoreo avisa que quien llega sin sesión no suma. Informativo: el contador de visitas se puede inflar descartando la cookie de sesión (consecuencia del diseño sin IP). 248 pruebas de megasistema OK.
