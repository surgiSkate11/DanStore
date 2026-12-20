# Módulo Tienda online (separado, por plan) y pedido online completo

Rama `feat/modulo-tienda-online` (worktree `.worktrees/tienda`), sobre `fix/lote3-modulos-plan` + `fix/lote3-facturacion-robusta`.
Fuentes: pedido de Fases 1-4 y objetivo "sin IA de pago" (L1-L4). Diagnóstico de la tienda: L5.

## Specs

- S1 (módulo): "quiero q se configure en el modulo de esz manera puedo agregar o uitar el modulo sgun el plan de cada dueño ya q si lo dejo en el perfil todos pueden personalizar la tienda sin permiso". Todo lo de la tienda (diseño, horarios de atención, cuentas, entrega y envío, WhatsApp, acceso de clientes) se edita solo dentro del módulo `tienda`; nada en el perfil.
- S2 (sin enlaces duplicados): "no quiero en el sistema enlaces cuando ya estan esas opciones por ejemplo como ver reportes en inicio cuando ya hay un modulo de reportes".
- S3 (cuentas por tienda): "Cada tienda va a tener su propio login, también eso se personaliza desde tienda online y cada usuario puede crear cuentas y hacer pedidos y conectarse". Decisión del dueño: "Cuenta por empresa". Correo único por empresa; sesión limitada a esa tienda; un cliente nunca entra al panel.
- S4 (pedido y WhatsApp): "luego esos pedidos enviarse por WhatsApp al WhatsApp de la tienda, al WhatsApp Business o WhatsApp normal de la tienda". Se guarda el pedido ANTES de abrir el enlace wa.me.
- S5 (flujo corto): "Define el máximo de pasos desde el carrito hasta confirmar" (decidido: 2), "el cliente ve el total con envío incluido ANTES de confirmar", "Estados claros: recibido, preparando, en camino o listo para retirar, entregado, cancelado".
- S6 (envío): "Pide solo lo imprescindible: nombre, teléfono y ubicación", zonas con tarifa fija (decidido), "Debe poder desactivarse para negocios sin entrega a domicilio".
- S7 (factura): "Online: la factura se genera al confirmar el pedido y se envía automáticamente por correo al cliente. Si no hay correo, queda disponible para el negocio y se puede reenviar." Consumidor final con 13 nueves y tope USD 50 (SRI).
- S8 (un solo motor): "Ambos canales usan el mismo motor de facturación, inventario y numeración. No dupliques lógica." "La confirmación y la facturación son atómicas e idempotentes".
- S9 (pruebas): "Implementación con pruebas automatizadas de ambos flujos: venta presencial, y pedido online con total, envío, factura y correo."

- S10 (Fase 4, temas): "Plantillas o temas base distintos. Colores, tipografías, logo, banner e imágenes. Variantes de diseño para el catálogo, las tarjetas de producto y la portada. Transiciones y animaciones suaves y modernas (aparición al hacer scroll, hover en productos, carrito animado), sin afectar el rendimiento. Respeta la opción de "reducir movimiento" del usuario. Diseño responsive, con prioridad en celular."
- S11 (Fase 4, dominio): "Por ahora NO implementar dominios propios por empresa. [...] Deja el campo del dominio personalizado preparado en el modelo para el futuro y dime qué implicaría hacerlo (DNS, certificados SSL, costo, hosting en Render)." Entregable: "propuesta de qué se puede personalizar, con cuáles plantillas, y lo que corresponde a cada plan."
- S12 (dos formas de crear cuentas): "1. Registro por parte del cliente: El propio cliente puede crear su cuenta desde la tienda, siguiendo el proceso de registro habitual. 2. Registro manual por parte del cajero: El cajero puede crear una cuenta directamente desde el sistema, sin que el cliente tenga que registrarse por su cuenta ni acceder previamente a la tienda." "Garantices que ambos mecanismos de registro funcionen correctamente y que no generen cuentas duplicadas."
- S13 (entrega segura): decisión del dueño (2026-12-19): "Código de activación en la factura" (un solo uso, vence en 7 días, solo sirve para crear su propia contraseña) en lugar de una contraseña impresa; ingreso con "Cédula o correo, cualquiera".
- S14 (centralizado): "El cliente no debe tener la opción de registrarse libremente desde la tienda virtual. La creación de cuentas debe estar centralizada y ser responsabilidad del cajero o del personal autorizado desde el sistema administrativo." Pasos: el cajero registra, el sistema evita duplicados, credenciales con "un identificador apropiado y una contraseña temporal aleatoria", el cliente inicia sesión con ellas, "En su primer acceso, debe poder establecer una contraseña personal", "Verifica que el cajero pueda gestionar correctamente las cuentas y que el cliente pueda recuperar su acceso cuando lo necesite."

## Tasks

- T1 · S1, S2 · horarios al módulo, umbral de stock fuera de la tienda, guía inicial solo con módulos del plan · commit: ver T3 (mismo commit)
- T2 · S3 · CuentaCliente por empresa: registro, ingreso, salida, sesión por tienda, aislamiento · commit: aad2791
- T3 · S6 · configuración de entrega (retiro/domicilio, zonas con tarifa) en el módulo · commit: este commit (junto con T1)
- T4 · S4, S5 · checkout de una pantalla con total y envío, estados legibles + en camino, enlace wa.me · commit: este commit (T4a: cuenta, zona, total con envío, wa.me con total; T4b "en camino" pendiente)
- T5 · S7, S8 · factura por correo al confirmar, reenviar, consumidor final SRI, motor único de stock · commit: este commit (factura por correo, reenviar, consumidor final 13 nueves y tope $50 en ambos canales; motor único de stock pendiente)
- T6 · S9 · pruebas de punta a punta de ambos canales y verificación independiente · commit: pendiente

- T7 · S10, S11 · temas, tipografía y variantes en el módulo; animaciones con reducir movimiento; campo de dominio sin activar; documento de propuesta por plan · commit: este commit
- T8 · S12, S13 · alta por el cajero con cédula y código de activación en la factura; activación; registro sin duplicados; ingreso con cédula o correo · commit: este commit (en integracion/entrega-final)
- T9 · S14 · sin registro libre; primer acceso con cédula + clave temporal en el ingreso; gestión en la ficha (estado, clave nueva, desactivar); recuperación por clave temporal sin bloquear la contraseña actual · commit: este commit (en integracion/entrega-final)

## Log

- L1-L4: pedidos del dueño del 2026-12-12 y 2026-12-13 (Fases 1-4 y objetivo "sin IA de pago"), en la conversación; specs citadas arriba.
- L5: relevamiento: StorefrontConfig sin uso; la tienda pública lee Empresa; horarios se editan en `perfil` sin guard; cuentas bancarias ya en el módulo; no existe auth de clientes.
- L6 (decisión): los datos visuales siguen en Empresa (sin migración de datos); StorefrontConfig se reutiliza para la configuración nueva de la tienda (entrega, acceso de clientes, WhatsApp).
- L7 (decisión): StorefrontConfig NO se reutiliza (campos duplicados con Empresa); la configuración nueva vive en `AjustesTienda` y `ZonaEnvio`. El umbral de stock pasa a Productos → «Ajustes de inventario».
- L8: T1: empresas/usuarios/productos/dashboard 558 pruebas (1 error de carrera por editar durante la corrida, repetida OK). T2: 14 OK + mutación. T3: 9 OK. Tras traer l3b: 125 OK.
- L9: T4a+T5: ventas+clientes+dashboard+sorteos 615 OK. Regresión encontrada y corregida: clientes y sorteos excluían solo el consumidor final de 10 nueves. Pruebas viejas ajustadas a la regla del SRI (venta de $100 como consumidor final → $40) y a la zona obligatoria del domicilio.
- L10 (GGA): la factura por correo usaba Cliente.email, que se comparte entre empresas por cédula (fuga de datos de otra empresa). Ahora solo el correo de la cuenta de la tienda de ESA empresa; prueba RED→GREEN. Notas menores anotadas: «Ver cliente» de consumidor final da 404 (comportamiento previo); nuevos_clientes del tablero no excluye al consumidor final.
- L11 (GGA, 2.ª ronda): un pedido con la cédula de un cliente de otra empresa ya no vincula esa ficha (usa consumidor final; la venta guarda la cédula y los datos escritos); el detalle de un pedido online muestra teléfono/correo de la venta, no de la ficha compartida. 616 OK.
- L12 (observaciones GGA de 68f8bb4): la factura sale por enviar_correo_saas (SMTP del panel); reenviar rechaza pendientes y anuladas; «Ver cliente» oculto para consumidor final; RUCS_CONSUMIDOR_FINAL en ventas/models. Pendiente anotado: los sorteos no filtran por ventas cobradas (previo). 618 OK.
- L13: T4b «en camino» (solo domicilio, cuenta como cobrado y retiene stock; cancelar devuelve el stock) y nombres para el cliente (Recibido, Confirmado, Preparando, Listo para retirar/enviar, En camino, Entregado, Cancelado). Pruebas que fijaban las listas de estados actualizadas. 633 OK.
- L14 (T6, verificación independiente): sin bloqueadores de aislamiento ni de sesión. Corregidos: en camino en el tablero de hoy; los nueves del consumidor final no crean ni renombran su ficha; zona con dígitos no ASCII o gigantes da 400; el correo de la factura nunca da 500 tras el commit; cédulas de puros nueves no evaden el tope de $50; JS: redirección sin '//' y Object.hasOwn. Pendientes de decisión del dueño: exige_cuenta por defecto en tiendas existentes; nombre del negocio en el perfil. Anotados (bajos): validate_password, límite por cuenta, verificar correo, recuperar contraseña, SMTP síncrono. 638 OK.
- L15: T7 Fase 4: temas (4), tipografías (3), tarjetas (3), portada (2), animaciones con reducir movimiento (antes no se respetaba), dominio propio validado y único sin enrutar; menú del grupo Tienda con Diseño/Entrega/Horarios/Cuentas. Prueba del asistente ajustada: confirmar deja el envío de la factura en on_commit, pero no avisa por WhatsApp. Suite completa: 1258 OK.
- L16 (T8): el cajero da acceso con la cédula; código de activación de un solo uso (7 días, cifrado, 5 intentos) en la factura en lugar de contraseña (OWASP ASVS 2.5.1); activación crea la contraseña; cédula única por empresa y obligatoria en el registro (sin duplicados entre los dos caminos); ingreso con cédula o correo; la cédula de la cuenta se usa en el pedido si no la escribe. Doc: docs/Cuentas de clientes de la tienda.md.
- L17 (T9): registro libre eliminado; el ingreso acepta la clave temporal y lleva a «Crea tu contraseña» (15 min, ligado a la clave vigente); recuperación por el personal; desactivar/reactivar; verificación de T8: D1 (500 con acentos), D3 (cédula normalizada), D4 (alta simultánea) corregidos; D2/D5 dejan de aplicar sin registro libre.
