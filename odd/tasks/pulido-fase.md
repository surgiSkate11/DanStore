# Pulido de la fase actual (P1): configuración de la tienda, compra pública y modales

Ramas desde `integracion/entrega-final` (incluye #51 y #52): `feat/pulido-config` (T1), `feat/pulido-compra` (T2), `feat/modales-creacion` (T3).

## Specs

- S1 (configuración): "En «Configura tu tienda», dentro de «Datos de tu tienda», al pulsar «Revisar», debe abrirse únicamente el formulario de datos básicos de la tienda." "Eliminar de esta sección la vista previa de la tienda en línea, porque corresponde a un módulo independiente." "Eliminar también las cuentas bancarias de «Configura tu tienda», ya que pertenecen al módulo de Tienda en línea." "Evitar que los mismos datos y opciones aparezcan en diferentes secciones." "Mantener el módulo de Tienda en línea con sus funcionalidades actuales." Aviso de configuración pendiente: "desaparecer automáticamente cuando se complete la información, sin generar recordatorios repetitivos".
  Decisiones del padre: página nueva «Datos de la tienda» (`datos_tienda`, módulo tienda editar) con `telefono_whatsapp`, redes (`instagram_url`, `facebook_url`, `tiktok_url`, `x_url`, `youtube_url`) y `sitio_web`, que SALEN del editor visual (el editor queda con colores, logo, textos de portada, mensaje promocional y su vista previa). El nombre del negocio se edita SOLO en Perfil (sale del editor). La guía pierde el paso de cuenta bancaria; si la tienda acepta transferencias y no hay cuentas activas, la pantalla de Entrega del módulo lo avisa. El paso Horario se completa solo al GUARDAR horarios (no al abrir la pantalla). El banner cuenta solo los pasos obligatorios pendientes. El menú del grupo Tienda suma «Datos de la tienda» y el editor sigue como «Colores, logo y textos».
- S2 (indicador): "cuando el usuario seleccione productos, debe visualizar claramente la cantidad elegida de cada uno. Por ejemplo, si selecciona cuatro unidades de un producto, debe aparecer un indicador numérico con el valor 4 en la esquina superior derecha de su imagen o tarjeta. Este indicador debe actualizarse dinámicamente al aumentar o disminuir las cantidades".
- S3 (WhatsApp): "El usuario pueda elegir entre solicitar su pedido por WhatsApp o realizar la compra directamente desde la página." y la regla de la Fase 1: "Guardar el pedido ANTES de redirigir". Decisión: «Pedir por WhatsApp» crea el pedido igual que «Hacer pedido» y después abre wa.me con el mensaje del pedido (número, productos, total); nunca abre WhatsApp sin pedido guardado.
- S4 (modales): "Nuevo producto: abrir un modal o popup dentro del módulo de Productos, sin redirigir a otra página." "Nuevo cliente: abrir un modal o popup dentro del módulo de Clientes." "Nueva venta: mantener la vista actual" "Nuevo sorteo: mantener su funcionamiento actual" "No modifiques los procesos que ya funcionan correctamente."
- S5 (criterios): "Prioriza una interfaz moderna, intuitiva, rápida y fácil de utilizar, especialmente desde dispositivos móviles." "No se trata de agregar funcionalidades por agregar". Textos en español, toasts para errores, filtrar por empresa, sin dependencias nuevas, prefers-reduced-motion.

## Tasks

- T1 · S1, S5 · configuración de la tienda sin duplicados · rama feat/pulido-config · commit: e6c4ae0 (datos_tienda, editor, entrega, menú) + 52f2246 (guía, horario, aviso)
- T2 · S2, S3, S5 · indicador de cantidad por tarjeta y WhatsApp que guarda el pedido · rama feat/pulido-compra · commit: pendiente
- T3 · S4, S5 · Nuevo producto y Nuevo cliente en modal · rama feat/modales-creacion · commit: pendiente
- P2 y P3 (direcciones guardadas, «Lo antes posible», Mis pedidos, seguimiento automático, reseñas): siguiente fase, no en estas ramas.

## Log

- L1: pedido del dueño del 2026-12-21 («Optimización y finalización de la fase actual del sistema»), en la conversación; specs citadas arriba.
- L2: análisis previo (explorer, 2026-12-21): «Revisar» abre el editor visual completo; nombre del negocio en Perfil y en el editor; cuentas bancarias en la guía y en el editor; el horario se marca completo al abrir la pantalla; el banner cuenta pasos opcionales; «Pedir por WhatsApp» no guarda pedido; badge a enganchar en renderCart(); patrón de modal con fetch en form_producto.html (tipo/categoría) y api_crear_cliente sin el gancho T10.
- L3: T1 hecho (2026-12-21). `datos_tienda` (/empresa/configuracion-tienda/datos/) con WhatsApp+redes+sitio; el editor ya no los trae ni el nombre; guía de 3 pasos sin cuenta bancaria; Horario se completa con `AjustesTienda.horario_confirmado_en` (migración 0036) solo al guardar; aviso del Inicio «falta N paso(s) obligatorio(s)»; Entrega avisa sin cuentas activas (la tienda siempre ofrece transferencia: METODOS_PUBLICOS). Pruebas actualizadas por cambio de spec: tests_configuracion_inicial (4→3 pasos, aviso, horario), tests_cuentas y tests_subidas (el editor ya no guarda nombre/WhatsApp/cuentas). Verde: empresas 440, dashboard 234, usuarios 59.
