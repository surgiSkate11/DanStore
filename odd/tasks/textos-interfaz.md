# Textos de la interfaz: más breves y directos

Rama `feat/textos-interfaz`. Reducir textos largos de la interfaz (sobre todo el panel de administración) sin perder información funcional.

## Specs
- S1 (pedido del dueño): "Realiza una revisión y optimización de los textos de toda la interfaz, especialmente en el panel de administración por ejemplo en la configuración SMTP. Objetivo: reducir textos, párrafos y descripciones innecesariamente extensos, sustituyéndolos por mensajes breves, claros y directos, sin perder información funcional importante. - Configuración SMTP: simplifica las explicaciones sobre el modo invitado, el envío de correos de prueba y otras opciones. - Pasarela de pago: reduce las descripciones extensas y conserva únicamente las indicaciones esenciales. - Panel de administración: revisa textos informativos, instrucciones y mensajes que ocupan demasiado espacio. - Buscador: elimina los párrafos explicativos innecesarios. Prioriza las opciones de búsqueda, filtros y controles directamente, evitando descripciones de varias líneas. Importante: cuida especialmente la jerarquía visual, el espaciado y la distribución de los componentes. ... No elimines funcionalidades ni información crítica. Aplica una redacción más minimalista, profesional y coherente con un sistema SaaS moderno."
- S2: una frase corta por indicación; las advertencias críticas (acciones irreversibles, seguridad, reglas SRI) se acortan o van en un «Más info» desplegable.
- S3: sin cambios de `help_text` en `empresas/models.py` (generan migraciones); textos y ayudas se sobrescriben en `forms.py` o en la plantilla.
- S4: no se tocan los archivos que editan otras ramas (clientes `_form_cliente`/`crear_cliente`/`detalle_cliente`/`lista_clientes`, `cupones/**`, `tenant_dashboard`, `tienda_publica`, `configuracion_tienda`, `datos_tienda`, `entrega_tienda`, `_sidebar`, productos `_form_producto`/`_modal_crear`/`form_producto`/`lista_productos`, `referidos/**`, `tienda/**`).

## Tasks
- T1 [S1-S3] Panel superadmin (`saas_*.html`, mensajes de `dashboard/views.py`). Route: worker.
- T2 [S1-S3] Catálogos, empresas, productos, sorteos, ventas, usuarios y clientes (plantillas no excluidas). Route: worker.
- T3 [S1] Ejecutar tests por app, `manage.py check` y commits por área.

## Log
- L1: Un worker previo se interrumpió con ~35 archivos sin commit; se revisó el diff y se conservó. Ningún archivo excluido estaba tocado.
- L2: Segunda pasada (rama `feat/textos-interfaz-2`) sobre los archivos excluidos de la primera: productos, clientes, empresas (tienda), cupones, referidos, reseñas y `tenant_dashboard`. `tienda_publica` y `tienda/**` quedaron fuera (los edita otra sesión). Un commit por área. Pruebas por app: productos 70, clientes 167, empresas 459, cupones 51, referidos 168, reseñas 52, dashboard 234, todas OK; `manage.py check` sin problemas. Se actualizaron 2 aserciones de texto (`referidos/tests_vistas.py`, `dashboard/tests_textos_modulos.py`) y el de `tests_inicio_con_vida.py`. GGA obligó a cambiar `alt="Preview del logo"` por «Vista previa del logo». Una corrida de `referidos` falló una vez por `IntegrityError` de slug en paralelo (no reproducida al repetir).
