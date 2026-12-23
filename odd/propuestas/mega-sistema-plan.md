# Mega sistema — diagnóstico y plan por fases (2026-12-21, solo lectura, sin aprobar)

Estado: **propuesta para decisión del dueño. No hay código escrito.** Encargo: `odd/HANDOFF.md` §3c. Contexto: `odd/propuestas/etapa-cliente-mega-sistema.md`.

**Base de lectura.** El `main` local (`a97d4ad`) está **69 commits atrás** de `origin/main` (`cc4c510` = `integracion/entrega-final`, PR #50–#52) y no tiene `clientes/cuentas.py`, `empresas/modulos.py` ni `ventas/auditoria.py`. Todo lo de «main» en este documento sale de `origin/main`. Las ramas en curso se leyeron solo con `git show`/`git diff`/`git grep` (sin checkout ni worktrees). Cita: `ruta:línea` (sin prefijo = `origin/main`; `[rama]` = esa rama).

| Rama | Commits sobre `origin/main` | Qué aporta al mega sistema |
| --- | --- | --- |
| `feat/compra-robusta` | 6 | `ReclamoPedido`, cancelar del cliente, `qr_pago` |
| `feat/cuenta-cliente` | 26 (nace de referidos) | registro libre con código, consentimientos, privacidad/términos, invitado primero |
| `feat/referidos` | 22 | verificación de correo, `empresas/correos.py`, cupones/premios |
| `feat/p2-compra-publica` | 2 | `DireccionEntrega`, «Mis pedidos» (¡sin ubicación/pin todavía!) |
| `feat/resenas` | 2 | app `resenas`, promedio por negocio, «Mis pedidos» (duplicado con P2) |
| `feat/pulido-config` | 3 | `AjustesTienda.horario_confirmado_en` (alerta «sin horario») |
| `feat/textos-interfaz` | **0** (apunta a `cc4c510`) | nada commiteado: su trabajo, si existe, está sin commit |

---

## 0. Resumen de una pantalla

- **Superadmin:** hoy puede listar/suspender negocios (`saas_empresas`, `toggle_estado_empresa`) pero **no hay nada** de «mega sistema»: ni interruptor, ni registro global, ni vista del cliente, ni visitas, ni alertas. Casi todo el insumo para monitorear ya existe (`Venta`, `RegistroAuditoria`, `HorarioAtencion`, `ZonaEnvio`, `Producto`, suscripción); faltan **visitas** y el **tiempo de confirmación** (hoy solo derivable del registro de auditoría).
- **Comprador:** hoy **no existe cuenta única**: `CuentaCliente` es por negocio y la sesión también (`clientes/cuentas.py:20`). No hay inicio público (`/` redirige a login), ni categorías de negocio, ni coordenadas en ningún modelo, y `Permissions-Policy` **bloquea** la geolocalización (`settings.py:579`). La compra de un solo negocio **ya es estructural** (carrito y pedido por `slug`).
- **Propuesta:** una app nueva **`megasistema`** (no toca `empresas`, así no suma otra colisión de migraciones) + perfil global **`Comprador`** enlazado a cada `CuentaCliente` mediante un **`VinculoComprador` con consentimiento**. `/tienda/<slug>/` queda **idéntico**. Nada se fusiona solo: la «migración» es un **enlace voluntario por negocio**.
- **Fases (9, pequeñas):** F1 activador con registro · F2 directorio `/explorar/` (apagado hasta el piloto) · F3 vista del cliente · F4 monitoreo y alertas · F5 cercanía (sin enviar la ubicación al servidor) · F6 cuenta única · F7 enlace + Mis pedidos global · F8 descargar/eliminar mis datos · F9 piloto. **F1–F4 solo dependen de `origin/main`.** F5–F8 dependen de integrar cuenta-cliente/referidos, P2 y reseñas.
- **Hay 4 migraciones en choque hoy** (`empresas/0036` ×3, `clientes/0005` ×2; ver §3, F0). Hay que resolverlas al integrar, antes de F5+.
- **Decisiones para el dueño (5):** D1 cómo se enlaza el comprador con cada negocio · D2 si faltar horario/productos/ubicación **bloquea** activar o solo avisa · D3 dónde vive la ubicación del comprador · D4 qué ve el superadmin de los pedidos · D5 cómo se lanza.

---

## 1. Qué existe y qué falta

### 1A. Módulo del superadmin

| Pieza | Qué existe hoy | Qué falta | Evidencia |
| --- | --- | --- | --- |
| Lista de negocios con buscador y filtros | Sí, en «Empresas»: buscador y filtro Todos/Activas/Suspendidas **en el navegador** (JS) | Columnas Tienda/Mega/categoría, filtros por módulo y estado mega, orden y paginación en servidor | `dashboard/views.py:344` (`saas_empresas` carga **todas** las empresas); `templates/dashboard/saas_empresas.html:159-166` |
| Activador por negocio | Solo suspender/activar el **negocio entero** (POST, solo superadmin) | Interruptor **mega** con motivo, que no suspenda nada más | `dashboard/views.py:381` (`toggle_estado_empresa`); `dashboard/urls.py:16` |
| Condición «módulo Tienda + acceso activo» | Existe la regla en Python | Un **equivalente en consulta SQL** (la regla es una `property`, no se puede filtrar) para listar el directorio sin cargar todo | `empresas/modulos.py:32` (`tienda_abierta`); `empresas/models.py:123` (`acceso_activo`), `:246` (`esta_vencida`) |
| Registro de quién/cuándo/motivo | **No sirve el actual:** exige una empresa y un objeto | Modelo global propio (append-only) | `ventas/models.py:492` (`empresa` obligatoria); `ventas/auditoria.py:5` |
| Menú del superadmin | Grupo «saas» con Empresas, Soporte, Pagos, Base de datos, Configuración | Entrada «Mega sistema» + mapa en `menu_lateral` | `templates/partials/_sidebar.html:25-36`; `dashboard/templatetags/menu_lateral.py:56` |
| «Vista del cliente» | **No existe.** La tienda ya es pública y admite marco del mismo origen; el superadmin puede abrirla (el decorador que lo redirige solo aplica a pantallas del panel) | Marco con aviso «Vista del cliente — sin pedidos reales» y **bloqueo de escrituras** del superadmin | `dashboard/views.py:1467` (`@xframe_options_sameorigin`); `empresas/mixins.py` (`requiere_modulo` redirige superadmin); `ventas/views_pedidos.py:74` (`pedido_crear` crea pedidos reales; el ingreso del superadmin como comprador no lo impide) |
| Monitoreo: visitas | **Nada** (ningún modelo ni contador) | Contador diario por negocio y origen, sin IP ni cookies | búsqueda en `origin/main`: sin modelo de visitas |
| Monitoreo: pedidos, cancelados | Pedidos = `Venta` con `canal='tienda'`; cancelado = estado `anulada` | Consultas agregadas por negocio | `ventas/models.py:183-189`; `ventas/pedidos.py:331-335` |
| Monitoreo: «rechazados» | Es del **comprobante**, no del pedido: rechazar deja el pedido en `pendiente_pago` | Contar `ComprobantePago.estado='rechazado'` (aclarar el término) | `ventas/pedidos.py:321-322` |
| Monitoreo: tiempo de confirmación | **No hay campo.** Sí hay dos marcas en auditoría: `pedido_creado` y `pedido_<acción>` | Calcularlo desde `RegistroAuditoria` (sin migración) o agregar `confirmado_en` | `ventas/pedidos.py:223`, `:520` |
| Monitoreo: reseñas | Solo en rama | `resumen()` por negocio (1 consulta c/u → usar agregado por `empresa`) | `[feat/resenas] resenas/servicio.py:49-54` |
| Monitoreo: reclamos abiertos | Solo en rama | `ReclamoPedido(atendido=False)` | `[feat/compra-robusta] ventas/models.py:441` |
| Alertas | **Nada.** Hay insumos: horario, productos, zonas, cuentas/QR de pago, suscripción, tickets | Reglas de alerta + vista + marca en el menú | `empresas/models.py:708` (`HorarioAtencion`), `:891` (`CuentaBancaria.activas_de`), `:977` (`ZonaEnvio.activas_de`), `:239` (`dias_restantes`); `[feat/pulido-config] empresas/models.py:932` (`horario_confirmado_en`); `[feat/compra-robusta] empresas/models.py:931` (`qr_pago`) |

Nota sobre «sin horario»: en `origin/main`, abrir la pantalla crea los 7 días abiertos 08:00–18:00 (`empresas/models.py:780-790`), así que **no se puede distinguir** «nunca lo configuró» de «lo dejó así». `feat/pulido-config` lo resuelve con `horario_confirmado_en`. La alerta «sin horario» depende de esa rama.

### 1B. Sitio del comprador

| Pieza | Qué existe hoy | Qué falta | Evidencia |
| --- | --- | --- | --- |
| Cuenta única por correo | **No.** `CuentaCliente` es de **una** empresa; correo único **por empresa**; sesión `tienda_cliente_<empresa_id>`; no es `auth.User` | Perfil global, sesión global y enlace | `clientes/models.py:52-90`; `clientes/cuentas.py:20-38` |
| Registro libre con código al correo | Solo en ramas | Integrar | `[feat/cuenta-cliente] dashboard/urls.py:40`, `clientes/registro.py:39`; `[feat/referidos] clientes/verificacion.py:22`, `empresas/correos.py:82` |
| Consentimientos, privacidad, términos | Solo en rama (por **cuenta de negocio**) | Equivalente para el perfil global | `[feat/cuenta-cliente] clientes/models.py:128` (`ConsentimientoCliente`) |
| Descargar / eliminar mis datos | **No existe**, aunque la política publicada lo promete | T4d de cuenta-cliente (pendiente) + versión global | `[feat/cuenta-cliente] templates/tienda/privacidad.html:39-42` |
| Inicio público | **No existe.** `/` → `home` → `dashboard_router` (`@login_required`) | `/explorar/` | `dashboard/views.py:232-240` |
| Categorías | Solo `Producto.categoria` (texto libre, por negocio) y `UserProfile.negocio_tipo` (5 rubros, en el **usuario**, no en la empresa) | Categoría **de negocio** (catálogo propio) | `productos/models.py:92`; `usuarios/models.py:74-80`, `:133` |
| Abierto/cerrado | **Sí**: `HorarioAtencion.esta_abierto(empresa, ahora)` | Usarlo en el directorio (1 consulta para todos, no 1 por negocio) | `empresas/models.py:812` |
| Cercanía | **No hay lat/lng en ningún modelo**; el navegador **no puede** pedir ubicación | Coordenadas del local, permiso `geolocation=(self)`, distancia (Haversine en JS) | `settings.py:579`; P2 aún sin pin: `[feat/p2-compra-publica] clientes/models.py:105` (`DireccionEntrega` sin coordenadas) |
| Reseñas | Solo en rama: una por pedido **completado**, visible/oculta | Mostrar promedio y cantidad en el directorio | `[feat/resenas] resenas/models.py:14`, `resenas/servicio.py:24-33` |
| Compra de un solo negocio | **Ya es así**: carrito en `localStorage` por `slug`, `pedido_crear` por `slug`, sesión por tienda | Solo **no mezclar** carritos en el mega; una prueba que lo fije | `templates/dashboard/tienda_publica.html:1502`; `dashboard/urls.py:39`; `ventas/views_pedidos.py:74` |
| Mis pedidos | **Dos versiones en ramas, misma ruta y mismo nombre** (`tienda_mis_pedidos`) | Dejar **una** (la de reseñas es la base según HANDOFF §2; P2 la extiende) | `[feat/p2-compra-publica] ventas/urls.py:43`; `[feat/resenas] clientes/urls_tienda.py:7`, `clientes/views_tienda.py:90` |
| Pedir cuenta para comprar | Hoy `exige_cuenta=True` por defecto (sin registro libre = solo compra quien pasó por caja); la rama lo cambia a `False` | Integrar | `empresas/models.py:913`; `[feat/cuenta-cliente] empresas/models.py:913` |
| Pagos gratuitos | Transferencia con comprobante y efectivo ya existen; QR del negocio en rama | Integrar compra-robusta | `ventas/pedidos.py:319-336`; `[feat/compra-robusta] empresas/models.py:931` |

**Dato de aislamiento que ya existe y hay que respetar:** `Cliente.ruc_cedula` es **único global** y la ficha se comparte entre empresas por M2M (`clientes/models.py:12`, `:19`); por eso la cuenta de tienda **no copia** el correo de esa ficha (`clientes/cuentas.py:120`). El perfil global **no debe leer ni escribir `Cliente`**.

---

## 2. Modelos y URLs propuestos (sin romper `/tienda/<slug>/`)

### 2.1 Principios
1. **App nueva `megasistema`**: todas las tablas nuevas viven ahí. Ninguna migración en `empresas`, `ventas` ni `clientes` → no agrava las colisiones del §3.
2. **`CuentaCliente` no cambia.** Se enlaza desde fuera con un modelo puente; las rutas `/tienda/<slug>/…` y sus nombres no se tocan.
3. **El comprador no es `auth.User`** (igual que hoy, `clientes/cuentas.py:1-6`): nunca entra al panel y el `TenantMiddleware` no le asigna empresa.
4. **Una sola función por regla compartida** (activar, enlazar, consentir), como `clientes/consentimientos.py` y `empresas/modulos.py`: las vistas solo la llaman.

### 2.2 Modelos (app `megasistema`)

| Modelo | Campos clave | Reglas |
| --- | --- | --- |
| `CategoriaMega` | `nombre`, `slug` (único), `icono`, `orden`, `activa` | La administra el superadmin; el dueño solo elige una |
| `AjustesMega` (una fila) | `publico` (bool, **False**), `actualizado_en` | Interruptor de lanzamiento (F2/F9) |
| `FichaMega` | `empresa` (1‑1), `activo` (bool), `categoria` (FK, null), `descripcion_corta` (120), `ciudad`, `latitud`/`longitud` (Decimal 9,6, null), `actualizado_en` | `activo` solo cambia con `activacion.cambiar()`; el dueño edita categoría/ubicación **solo de su empresa** |
| `CambioMega` (solo se agrega) | `empresa` (FK `SET_NULL`) + `empresa_nombre`/`empresa_slug` (copia), `usuario` (`SET_NULL`) + `usuario_nombre`, `accion` (`activar`/`desactivar`), `motivo` (obligatorio), `plan_nombre`, `creado` | `save`/`delete` bloqueados como `ConsentimientoCliente`; **no** usa `RegistroAuditoria` (ver §1A) |
| `VisitaDia` | `empresa`, `fecha`, `origen` (`directo`/`explorar`), `total` | Único `(empresa, fecha, origen)`; suma con `F()`; **sin IP, sin cookie, sin id de persona** |
| `Comprador` | `email` (único en minúsculas), `nombre`, `telefono` (opc.), `password` (hash), `verificado_en`, `activo`, `creado_en`, `ultimo_ingreso`, `eliminado_en` | **Sin cédula** (minimización); correo verificado con código antes de activarse |
| `VinculoComprador` | `comprador`, `cuenta` (1‑1 a `CuentaCliente`), `empresa` (copia, para filtrar sin joins), `creado_en`, `revocado_en` | Único `(comprador, empresa)` mientras no esté revocado; **es** el registro del consentimiento por negocio |
| `ConsentimientoComprador` (solo se agrega) | `comprador`, `finalidad` (`terminos_plataforma`, `enlace_negocio`), `vinculo` (null), `version`, `otorgado_en`, `ip`, `revocado_en` | Mismo patrón que `[feat/cuenta-cliente] clientes/consentimientos.py`; promociones **siguen siendo por negocio** |

**Funciones únicas (módulos con la regla, las vistas solo llaman):**
- `activacion.cambiar(empresa, usuario, activo, motivo)`: en una transacción valida `tienda_abierta(empresa)` (solo para **activar**), actualiza `FichaMega.activo` y agrega `CambioMega`.
- `visibles()`: consulta SQL del directorio = `FichaMega.activo` ∧ `AjustesMega.publico` ∧ empresa `activa` ∧ suscripción vigente ∧ plan con módulo `tienda` (comparación sin distinguir mayúsculas, como `modulos_del_plan`, `empresas/modulos.py:17`). Una **prueba de paridad** la compara con `tienda_abierta()` en todos los casos (suspendida a mano, vencida, sin suscripción, sin módulo).
- **Ocultar solo al perder acceso:** si el negocio se suspende o vence, `visibles()` ya lo excluye **sin escribir nada** y vuelve solo al renovar; la bandera y el historial no cambian.
- `enlace.enlazar(comprador, empresa, ...)` y `enlace.revocar(...)` (ver 2.4).

### 2.3 URLs

**Tienda actual: sin cambios** (`dashboard/urls.py:33-42` y rutas de ramas). Solo se añaden dos cosas opcionales: `?desde=explorar` (para contar la visita; no se guarda por persona) y un enlace «← Volver a Explorar» si el negocio está en el mega.

| Zona | Ruta | Para qué |
| --- | --- | --- |
| Superadmin (prefijo igual a `saas/…`) | `/saas/mega/` | Lista con buscador y filtros (estado mega, categoría, plan, alertas) |
| | `/saas/mega/<empresa_id>/` | Ficha del negocio: indicadores 30 días + alertas |
| | `POST /saas/mega/<empresa_id>/activar/` y `…/desactivar/` | Solo POST + solo superadmin; pide motivo |
| | `/saas/mega/historial/` | Registro global (`CambioMega`) |
| | `/saas/mega/alertas/` | Todas las alertas abiertas |
| | `/saas/mega/vista-cliente/` | Marco del mismo origen con el mega y cada tienda |
| | `POST /saas/mega/publicar/` | Interruptor `AjustesMega.publico` |
| | (categorías) | Arrancar con el panel genérico `saas/control-panel/…` (`dashboard/urls.py:24-29`); pantalla propia después |
| Dueño del negocio (módulo Tienda online) | `/empresa/configuracion-tienda/mega/` | Elegir categoría, descripción corta y **ubicación del local**; solo su empresa; permiso `requiere_modulo('tienda','editar')` |
| Comprador (prefijo libre: no choca con `/tienda/`, `/clientes/`, etc.) | `/explorar/` | Inicio: categorías, buscador, abiertos ahora, mejor calificados, cercanía |
| | `/explorar/c/<categoria>/` | Negocios de una categoría |
| | `/explorar/cuenta/registro/` · `ingresar/` · `verificar/` · `salir/` | Cuenta única con código al correo |
| | `/explorar/cuenta/` | Mi perfil, negocios enlazados, consentimientos |
| | `/explorar/cuenta/pedidos/` | Mis pedidos de **todos** mis negocios enlazados |
| | `/explorar/cuenta/negocios/<slug>/enlazar/` · `desenlazar/` | Enlace explícito por negocio |
| | `/explorar/cuenta/descargar/` · `eliminar/` | Derechos de acceso y eliminación |

Sesión del comprador: clave **propia** `comprador_id`; no pisa `tienda_cliente_<empresa_id>` (`clientes/cuentas.py:20`).

### 2.4 Cómo se enlaza con `CuentaCliente` y cómo se «migra»

**Enlace (primera compra o «Pedir en este negocio»)**, todo dentro de una transacción y siempre con `empresa=` de la URL:
1. Se muestra: «Se compartirá tu nombre, correo y teléfono con **{negocio}** para tu pedido.» y se registra el consentimiento (D1).
2. **No hay `CuentaCliente` con ese correo en el negocio →** se crea una con `origen='tienda'` (se reutiliza ese valor para **no** tocar `ORIGEN_CHOICES` en `clientes/models.py:66` y evitar otra migración), con el **correo ya verificado** del perfil global y sin contraseña propia (`make_password(None)`, como en `clientes/cuentas.py:123`).
3. **Ya existe una `CuentaCliente` con ese correo →** solo se enlaza si la persona **ingresa a esa tienda con sus credenciales** (`autenticar`, `clientes/cuentas.py:41`). Igualar correos **no basta**: la cuenta de negocio no marca si su correo fue verificado, y enlazar por simple coincidencia permitiría adueñarse del historial de otra persona.
4. Se crea el `VinculoComprador`. Una función `cuenta_de_la_sesion(request, empresa)` (`clientes/cuentas.py:24`) pasa a **buscar también el vínculo** del comprador con sesión: así `tienda_publica`, `pedido_crear`, «Mis pedidos», reseñas y direcciones funcionan **sin cambios**.
5. Revocar el enlace marca `revocado_en`; la cuenta del negocio **sigue siendo del negocio** (pedidos y facturas se conservan por obligación contable).

**Migración desde `CuentaCliente` por empresa a perfil global (en 3 pasos, nada se fusiona solo):**

| Paso | Qué hace | Riesgo cubierto |
| --- | --- | --- |
| M1 | Migración **solo aditiva** de `megasistema` (tablas nuevas). No toca filas existentes ni otras apps | Cero pérdida de datos; reversible |
| M2 | **Enlace perezoso y voluntario**: al verificar su correo el comprador ve «Encontramos cuentas con este correo en N negocios» y elige cuáles enlazar, cada una con la prueba del punto 3 | Fusionar identidades entre negocios sin que la persona lo sepa es **otra finalidad** de tratamiento (LOPDP) |
| M3 | Comando de solo lectura `contar_correos_repetidos` (conteos, sin mostrar datos) para estimar cuánta gente tiene cuenta en 2+ negocios | Decidir sin exponer información |

---

## 3. Fases pequeñas (cada una entregable y probable)

Convención del proyecto: una rama y un worktree por fase, pruebas primero, commits ≤ ~400 líneas, una app por corrida de pruebas con `timeout 900`, `makemigrations --check` limpio, suite también en PostgreSQL (el CI lo usa).

| Fase | Entregable (lo que el dueño puede ver) | Pruebas clave | Depende de |
| --- | --- | --- | --- |
| **F0 · Orden de integración** (sin funcionalidad) | `main` local al día con `origin/main`; **migraciones sin choque**; una sola «Mis pedidos» | `makemigrations --check`; `migrate` desde cero en SQLite y PostgreSQL | Todas las ramas. Choques hoy: `empresas/0036` ×3 (`pulido-config`, `referidos`, `compra-robusta`) + `0037` de cuenta-cliente; `clientes/0005` ×2 (`referidos`, `p2`); `ventas/0021` solo compra-robusta. Rutas repetidas: `tienda_mis_pedidos` (P2 y reseñas) |
| **F1 · Activador con registro** | App `megasistema`; menú «Mega sistema»; lista con buscador y filtros; activar/desactivar con **motivo**; historial global; categorías | Solo superadmin (403 al resto, también al dueño); solo POST; no activa si `tienda_abierta` es falso; el historial no se edita ni borra; el dueño de un negocio no ve nada de otro | **Solo `origin/main`** (puede arrancar ya, en paralelo a F0) |
| **F2 · Directorio `/explorar/`** | Inicio con categorías, buscador, abierto/cerrado y tarjetas; **404 para el público mientras `publico=False`** (el superadmin sí lo ve) | Paridad `visibles()` vs `tienda_abierta`; no aparece un negocio suspendido/vencido/sin módulo; **no expone** datos personales ni de otros negocios; número fijo de consultas (sin N+1) | F1. Promedio de reseñas: `feat/resenas` (sin ella, se oculta la estrella) |
| **F3 · Vista del cliente** | `/saas/mega/vista-cliente/` con marco y aviso; **bloquea todo POST del superadmin** a `/tienda/…` y `/explorar/…` salvo salir | Un superadmin no crea pedido, comprobante, reseña ni cuenta; GET sí funciona; el dueño no accede | F2. Se hace con un middleware pequeño (no edita `views_pedidos.py`, que tocan 3 ramas) |
| **F4 · Monitoreo y alertas** | Ficha por negocio con visitas, pedidos, cancelados, comprobantes rechazados, tiempo de confirmación, reseñas, reclamos abiertos; alertas (ver 3.1); marca en el menú | Cada indicador filtrado por empresa con **dos negocios** de datos cruzados; el superadmin ve **solo conteos** (D4); el contador de visitas no guarda IP | F1. «Sin horario»: `feat/pulido-config`; reclamos: `feat/compra-robusta`; reseñas: `feat/resenas` (cada indicador se activa al integrar su rama) |
| **F5 · Cercanía** | El dueño marca la ubicación de su local; el directorio ordena por cercanía con «Usar mi ubicación» | La ubicación del comprador **no llega al servidor** (prueba de que ninguna petición la lleva); sin permiso, el directorio funciona igual; negocios sin ubicación van al final | F2 y **P2** (el pin con Leaflet/OSM «ofrecido» a esa sesión, `HANDOFF §3b`; hoy P2 no lo trae). Abrir `geolocation=(self)` en `settings.py:579` solo para esas páginas |
| **F6 · Cuenta única** | Registro/ingreso/perfil del comprador con código al correo; términos de la plataforma versionados | Código de 6 dígitos con vencimiento e intentos (patrón de `clientes/verificacion.py`); límite por IP (`django_ratelimit` ya está); sin cuenta activa hasta verificar; consentimiento sin casilla premarcada | **cuenta-cliente + referidos** integrados (correo transaccional, verificación, textos legales) |
| **F7 · Enlace y Mis pedidos global** | «Pedir en este negocio» enlaza/crea `CuentaCliente`; «Mis pedidos» de todos los negocios con «Volver a pedir» | **Matriz de aislamiento:** comprador A nunca ve pedidos/cuentas de B; negocio X nunca ve cuentas de Y; enlace por coincidencia de correo **sin** credenciales se rechaza; revocar deja los pedidos del negocio intactos | F6, P2 (direcciones, volver a pedir) y reseñas (una sola «Mis pedidos») |
| **F8 · Mis datos** | «Descargar mis datos» (JSON) y «Eliminar mi cuenta» del perfil global; revocar enlaces y consentimientos | La descarga contiene **solo lo de esa persona**; eliminar anonimiza el perfil, revoca enlaces y conserva ventas por obligación contable; historial de consentimientos se conserva | cuenta-cliente T4d (hoy **pendiente**; la política ya lo promete) |
| **F9 · Piloto y apertura** | 1–2 negocios reales activados; `publico=True` solo al aprobarlo el dueño; revisión de seguridad | Suite completa en PostgreSQL; consola del navegador revisada con CSP en modo reporte (`settings.py:592`); prueba en celular | Todas |

### 3.1 Alertas propuestas (se calculan al abrir la pantalla; no hacen falta tareas programadas)

| Alerta | Regla | Fuente |
| --- | --- | --- |
| Sin horario | `horario_confirmado_en` vacío | `[feat/pulido-config]` |
| Sin productos | 0 productos `disponible` con `stock ≥ 1` | `productos/models.py:149`, `:187` |
| Sin forma de pago | sin `CuentaBancaria` activa ni `qr_pago` | `empresas/models.py:891`; `[feat/compra-robusta]` |
| Domicilio sin zonas | `domicilio_activo` y 0 `ZonaEnvio` activas | `empresas/models.py:912`, `:977` |
| Reclamos sin atender | `ReclamoPedido` abierto > 48 h | `[feat/compra-robusta]` |
| Pedidos sin confirmar | `pendiente_pago` > 2 h | `ventas/pedidos.py:321` |
| Suscripción por vencer | `dias_restantes` ≤ 7 | `empresas/models.py:239` |
| Sin ubicación / categoría | `FichaMega` incompleta | F1/F5 |

Los umbrales (48 h, 2 h, 7 días) son valores iniciales a validar en el piloto.

---

## 4. Decisiones para el dueño (máx. 5)

**D1. ¿Cómo se enlaza el comprador con cada negocio?**
- A) Automático en la primera compra, sin avisar.
- B) **Con aviso y confirmación por negocio** («se compartirá tu nombre, correo y teléfono con X»), y para cuentas que ya existían, solo si ingresa con sus credenciales de ese negocio.
- C) Fusionar por correo todas las cuentas existentes sin preguntar.
- **Recomendación: B.** A y C comparten datos entre negocios sin que la persona lo sepa (otra finalidad en la LOPDP) y C además permite que alguien se adueñe de un historial ajeno.

**D2. ¿Qué pasa si a un negocio le falta horario, productos o ubicación?**
- A) **Bloquea la activación** hasta que esté completo.
- B) Se activa si tiene Tienda y acceso (lo que ya aprobaste) y las faltas **solo generan alertas**.
- C) Se activa, pero queda oculto del directorio hasta completarse.
- **Recomendación: B** para la regla de activar (mantiene lo de §3c) **más** una excepción: sin ubicación va al final de «cercanía», no se oculta. Si más adelante ves malos negocios en el directorio, se endurece a C sin cambiar el modelo.

**D3. ¿Dónde vive la ubicación del comprador?**
- A) **Solo en su navegador**: se usa para ordenar por distancia y no se envía ni se guarda.
- B) Se guarda en su cuenta para recordarla.
- C) Se pide dirección escrita y se guarda una zona.
- **Recomendación: A.** Es gratis (geolocalización del navegador + fórmula de distancia), no crea un dato sensible en tu base y evita pedir un consentimiento extra. La dirección de **entrega** sigue guardándose, pero por negocio y con su propio consentimiento (P2).

**D4. ¿Qué ve el superadmin del movimiento de cada negocio?**
- A) **Solo conteos y tiempos** (pedidos, cancelados, rechazados, reclamos, reseñas, visitas).
- B) Además la lista de pedidos con nombre y teléfono del cliente.
- **Recomendación: A.** El monitoreo sirve para dar soporte y detectar problemas; con conteos alcanza y los datos personales de un negocio no deben ser visibles fuera de él (tu regla de aislamiento). Si hace falta ver un caso concreto, que el negocio lo comparta por soporte.

**D5. ¿Cómo se lanza?**
- A) Público desde que exista la primera activación.
- B) **Piloto cerrado:** el directorio queda apagado (`publico=False`) y solo lo ve el superadmin hasta probar con 1–2 negocios amigos; luego se abre con tu aprobación.
- C) Esperar a que estén integradas todas las ramas.
- **Recomendación: B.** F1–F4 no dependen de las ramas pendientes y el interruptor evita exponer un directorio vacío o incompleto. Antes de abrir al público, conviene que una persona con criterio legal revise textos y consentimientos.

---

## 5. Riesgos y cómo se cubren

### 5.1 Aislamiento entre negocios

| Riesgo | Origen | Cómo se cubre | Fase |
| --- | --- | --- | --- |
| Ficha `Cliente` compartida entre empresas | `clientes/models.py:12`, `:19` | El perfil global no lee ni escribe `Cliente`; solo enlaza `CuentaCliente` | F6–F7 |
| El perfil global filtra datos de un negocio a otro | Diseño nuevo | `VinculoComprador.empresa` en cada consulta; «Mis pedidos» se arma **por vínculo** (`Venta.cuenta_cliente ∈ cuentas del comprador`); matriz de pruebas con 2 compradores × 2 negocios | F7 |
| Tomar una cuenta de negocio por coincidir el correo | `CuentaCliente.email` sin marca de verificación | Enlazar existentes **solo** con credenciales del negocio (2.4, paso 3) | F7 |
| El directorio publica de más | Nuevo | Solo nombre, logo, categoría, horario, promedio y ubicación **del local** (dato que el dueño decide publicar); nunca clientes ni pedidos | F2 |
| El superadmin ve datos de clientes | Nuevo | Monitoreo solo con conteos (D4); la «vista del cliente» no escribe | F3–F4 |
| Reseña muestra al cliente | Rama | Ya muestra solo el primer nombre (`[feat/resenas] resenas/models.py:44`); se mantiene | F2 |
| Caché mezcla páginas de personas | Nuevo | Páginas con sesión en `never_cache` (como `clientes/views_tienda.py:36`) | F6–F7 |
| El comprador entra al panel | Riesgo clásico | No es `auth.User` ni tiene `UserProfile` | F6 |
| Regla de «tienda abierta» duplicada y distinta | `acceso_activo` es `property` | Una sola consulta `visibles()` + prueba de paridad | F2 |

### 5.2 LOPDP (derechos y principios que pediste cubrir)

| Tema | Cómo se cubre | Fase |
| --- | --- | --- |
| **Consentimiento** | Modelo propio solo-agregar (finalidad, versión, fecha, IP, revocado); casillas **vacías**; promociones/sorteos aparte y **por negocio** | F6–F7 |
| **Finalidad** | Tres finalidades separadas: términos de la plataforma, enlace con un negocio, promociones. Nada se reutiliza para otra cosa (ni fusión de cuentas) | F6–F7 |
| **Minimización** | El perfil global **no guarda cédula**; la cédula se pide por negocio solo cuando hace falta (plan de cuenta-cliente S5); visitas **sin IP ni cookies** | F4, F6 |
| **Acceso y portabilidad** | «Descargar mis datos» (JSON) | F8 |
| **Rectificación** | Perfil editable; el negocio corrige lo suyo | F6 |
| **Eliminación** | «Eliminar mi cuenta»: anonimiza el perfil, revoca enlaces; las ventas se conservan por obligación contable, como ya dice la política | F8 |
| **Oposición / revocar** | Revocar promociones y cada enlace en un clic | F7 |
| **Ubicación** | Solo en el navegador (D3-A): ninguna petición la lleva; permiso `geolocation=(self)` solo en páginas necesarias | F5 |
| **Terceros** | Si más adelante hay mapa, los mosaicos de OpenStreetMap reciben la IP y la zona vista: declararlo en la política. El directorio **no necesita mapa** | F5+ |
| **Registro de lo hecho** | `CambioMega` (activaciones) y consentimientos append-only; `auditar()` en las acciones por negocio | F1, F6 |
| **Incidentes** | Protocolo de notificación de 5 días ya propuesto en la etapa anterior; falta redactarlo | F9 |
| **Revisión legal** | Este plan no es asesoría jurídica: textos y consentimientos deben revisarse antes de abrir al público | F9 |

### 5.3 Otros riesgos del proyecto

| Riesgo | Cómo se cubre |
| --- | --- |
| **Colisiones de migraciones y rutas** entre ramas (§3 F0) | F0 antes de F5+; el mega usa solo una app nueva; renumerar con dependencia explícita y correr `makemigrations --check` |
| Registrar compradores gasta el cupo de correos (`smtp_daily_limit`, 500 por defecto: `empresas/models.py:620`) | Límite por IP y por correo, reenvío cada 60 s; vigilar el cupo en el piloto; es el principal costo «escondido» si crece |
| Directorio lento con muchos negocios (la base gratuita se duerme) | Una consulta con agregados (promedio, abierto/cerrado) y paginación; sin 1 consulta por negocio |
| OpenStreetMap sin SLA y con política de uso | Directorio sin mapa; mapa solo donde ya lo usa P2 y con atribución |
| `Permissions-Policy` es global | Cambiarla solo a `geolocation=(self)` y mantener cámara/micrófono/pago bloqueados; ajustar la prueba `tiendita_project/tests_seguridad.py:139` |
| Lo que pasa en SQLite falla en PostgreSQL | Correr la suite de cada fase en PostgreSQL temporal (HANDOFF §1) |
| `feat/textos-interfaz` sin commits | Tratarlo como bajo riesgo de choque (solo textos); repasar al integrar |
| Local `main` desactualizado | F0 lo actualiza; nadie debe basar una rama nueva en `a97d4ad` |

---

## 6. Qué NO incluye este plan (a propósito)
- Cobros, comisiones, suscripciones del comprador ni pasarelas pagas (tu regla: solo opciones gratuitas).
- Contra entrega con topes, favoritos, comparar, facturación electrónica y GPS del repartidor: quedan para después del piloto (HANDOFF §3b).
- Cambios a `/tienda/<slug>/`: ninguno de comportamiento; solo un parámetro opcional de origen y un enlace de vuelta.

## Respuestas del dueño (2026-12-21)
Respondidas sobre la versión anterior del plan (sesión 07c5, sobrescrita por esta). Aplicar por tema:
- Quién activa un negocio: **solo el superadmin** (sin «quiero aparecer» del negocio).
- Datos que recibe un negocio al vincular la cuenta global: solo lo necesario, con casilla por negocio.
- Ubicación del comprador: GPS solo en el navegador, no se guarda.
- Categorías: lista corta controlada por el superadmin.
- Responsable LOPDP y revisión legal: pendiente.
- (Plan de la sesión 44c7, decisiones D1–D5) D1 enlace comprador–negocio: con aviso y confirmación por negocio (equivale a «solo lo necesario, con casilla»).
- D2 faltantes: **bloquear la activación** si falta horario, productos o ubicación, mostrando un toast general del sistema («Falta completar datos del negocio para activarlo»); la lista de lo que falta se ve en la ficha del negocio.
- D3: GPS solo en el navegador (ya respondida).
- D4: el superadmin ve solo conteos y tiempos, sin datos personales.
- D5: **piloto cerrado** (directorio apagado hasta que el dueño lo abra).
- Legal: **plantillas propias sin revisión de abogado** (decisión del dueño; riesgo aceptado y documentado en docs/Datos personales (LOPDP).md).
