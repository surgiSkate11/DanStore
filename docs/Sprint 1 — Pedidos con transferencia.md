# Sprint 1 — Facturación rápida y pedidos con pago por transferencia

Versión 3.x.x · Ramas `feat/facturacion-rapida` (3.1.0–3.9.0) y `feat/sprint-1-pedidos` (3.10.0–3.17.0) · Planes técnicos: [`odd/tasks/facturacion-rapida.md`](../odd/tasks/facturacion-rapida.md) y [`odd/tasks/sprint-1-pedidos-transferencia.md`](../odd/tasks/sprint-1-pedidos-transferencia.md) (la spec, con sus decisiones S1–S18 y su registro L1–L25)

## 1. Qué cambia en una línea

Hoy el carrito de la tienda pública solo arma un mensaje de WhatsApp y no guarda nada, y la venta de mostrador acepta datos inválidos y es lenta. Con el Sprint 1, **la venta de mostrador se registra e imprime en menos de 30 segundos con cálculos correctos**, y **el pedido de la tienda queda registrado** en el sistema: el cliente paga por transferencia (o en efectivo al retirar) y el dueño lo confirma con un toque.

## 2. Mejoras de la nueva versión

### Para el cliente final

| Antes | Con el Sprint 1 |
| --- | --- |
| Arma el carrito y escribe por WhatsApp | Envía el pedido desde la tienda y queda guardado |
| No elige cómo recibirlo | Elige **retiro** o **domicilio** y la **hora** |
| Pide las cuentas por chat | Ve las cuentas bancarias del negocio en la página de su pedido |
| Manda la foto de la transferencia por chat | Sube el comprobante en la página de su pedido |
| No sabe en qué va su pedido | Consulta el estado con un enlace privado (UUID, no un número que se pueda adivinar) |
| Solo transferencia | También **efectivo al retirar** (solo con retiro) |
| No puede programar la entrega | Elige **hoy u otro día**; se valida contra el horario de atención del negocio |
| Ve el total aproximado | Ve subtotal, IVA y total antes de confirmar; el total real lo calcula el servidor |
| Escribe a mano al negocio para avisar | Un botón **Avisar por WhatsApp** (opcional) con el número de pedido y el enlace; el pedido ya está guardado aunque no lo toque |

### Para el dueño del negocio

| Antes | Con el Sprint 1 |
| --- | --- |
| Copia el pedido del chat a una venta | La venta se crea sola, con canal `tienda` |
| Revisa el banco y responde a mano | Panel de pedidos por estado, con la imagen del comprobante |
| — | **Confirma o rechaza** el pago con un toque |
| Ajusta el stock a mano | El stock se descuenta al confirmar y vuelve si el pedido se anula |
| — | Administra sus cuentas bancarias desde la configuración de la tienda |
| — | Define sus **horarios de atención** en Mi Perfil (lunes a domingo, abierto/cerrado, apertura y cierre) |
| — | Acepta un pedido en efectivo con un toque y lo marca cobrado al entregarlo |

### Estados de un pedido

```
pendiente_pago → pagado → en_preparacion → listo → completada (entregado)
        ↘ anulada (cancelado), en cualquier momento antes de completada
```

Efectivo al retirar: `pendiente_pago` → el dueño lo acepta → `en_preparacion` → `listo` → `completada` al cobrar.

Se reutilizan `completada` y `anulada`, que ya existen. Los reportes e ingresos cuentan solo pedidos `completada`: un pedido sin pagar no es una venta.

## 3. Facturación rápida en mostrador

Prioridad del dueño del producto antes de los pedidos por transferencia. Versiones 3.1.0 a 3.7.0. Evoluciona la pantalla `crear_venta`; no crea una pantalla nueva y no agrega dependencias (Django y JavaScript simple).

### Qué cambia para el vendedor

| Antes | Con la facturación rápida |
| --- | --- |
| El IVA acepta `-5`, `150` o texto (error 500) | Rango 0–30 % con 2 decimales, validado en el servidor y en el formulario |
| Descuento, envío y otros gastos aceptan negativos y texto; el descuento puede superar el subtotal | Se rechazan con un mensaje en español y no se crea la venta |
| El IVA se calcula antes del descuento y con el % vigente al editar | IVA sobre (subtotal − descuento), con el % guardado en cada venta |
| Un doble clic o un reenvío puede crear dos ventas | Una sola transacción con bloqueo de stock; el reenvío no duplica |
| Lista cortada en 200 productos, sin campo de cantidad | Buscador por nombre o código, una fila por producto con cantidad |
| Hay que navegar para empezar otra venta | Tras guardar, la misma pantalla ofrece imprimir, descargar, compartir o nueva venta |
| La factura impresa y el detalle no muestran el IVA | Ambos muestran la línea de IVA |

### Flujo con teclado

`escribir` el nombre o código → `Enter` agrega el primer resultado → `F9` guarda → `Enter` imprime el ticket → `N` empieza una venta nueva.

Tras guardar aparece "Venta N° … guardada — $total" con: Imprimir ticket, Descargar PDF, Compartir, Nueva venta y Ver detalle. "Imprimir al guardar" es una preferencia por dispositivo, apagada por defecto, sin migración. Si hay un error, la pantalla conserva lo cargado.

### Regla de IVA y redondeo

- Los precios de `Producto` **se guardan sin IVA**. El IVA se suma al facturar sobre (subtotal − descuento).
- Se usa el % de IVA **guardado en la venta al crearla**; las ventas existentes reciben el % actual de su empresa, sin recalcular totales.
- **Envío y otros gastos no llevan IVA**: pueden corresponder, por ejemplo, a una florería con entrega a domicilio.
- Redondeo `ROUND_HALF_UP` a 0,01; el cálculo vive en el servidor y el JavaScript solo lo muestra.

## 4. Reglas que no se negocian

- **El precio lo calcula el servidor**, nunca el navegador. Los precios publicados **no incluyen IVA**: el IVA se suma al final, con la regla de la sección 3. En un pedido de la tienda con subtotal de $5,00, el total mostrado es $5,00 más el IVA de la empresa sobre ese subtotal, más el envío si lo hay.
- **Una empresa nunca ve ni toca pedidos, cuentas o comprobantes de otra** (prueba de aislamiento en cada pantalla y acción).
- **Comprobantes seguros (RS-08):** solo imágenes reales verificadas con Pillow, máximo 5 MB y nombre aleatorio. Un `.html` renombrado a `.jpg` se rechaza.
- **Cabeceras de seguridad (RS-07):** Content-Security-Policy con `django-csp==4.0`, Referrer-Policy, Permissions-Policy y `X-Frame-Options`. Hoy en modo solo-reporte (`CSP_REPORT_ONLY=True`).
- **Rutas públicas limitadas:** 10 pedidos y 10 subidas por minuto por IP, con el mismo límite del Sprint 0 (IP desde `tiendita_project.utils.obtener_ip_cliente`).
- **Datos de clientes existentes protegidos:** si alguien escribe una cédula que ya existe, el pedido se vincula sin modificar ni mostrar los datos guardados de esa persona.
- **Datos históricos intactos:** la facturación rápida no altera ventas ya guardadas ni quita funciones existentes (`detalle_venta`, `factura_pdf`, `editar_venta`, `lista_ventas`, compartir).

## 5. Tareas y versiones

### Facturación rápida (rama `feat/facturacion-rapida`)

IVA y gastos validados, IVA sobre (subtotal − descuento) con el % guardado por venta, guardado atómico con bloqueo de stock, pantalla rápida con teclado y línea de IVA en factura y detalle (3.1.0–3.9.0, detalle en `odd/tasks/facturacion-rapida.md`).

### Pedidos con transferencia (rama `feat/sprint-1-pedidos`)

| Versión | Tarea | Riesgo |
| --- | --- | --- |
| 3.10.0 | T1: campos de `Venta`, estados, canal, token (migraciones ventas 0012–0014) · 3.10.1 reportes solo con ventas cerradas · 3.10.2 horarios de atención en Mi Perfil (empresas 0026) · 3.10.3 fecha y hora de entrega (ventas 0015) | Datos |
| 3.11.0 | T2: cuentas bancarias por empresa (empresas 0027) | Aislamiento |
| 3.12.0 | T3: ruta pública para crear el pedido y página del pedido por token | Seguridad y concurrencia |
| 3.13.0 | T4: subida del comprobante (`ComprobantePago`, ventas 0016) | Seguridad |
| 3.14.0 | T5: panel del dueño: confirmar, rechazar, avanzar y anular, con stock bloqueado | Datos y concurrencia |
| 3.15.0 | T6: cabeceras de seguridad RS-07 con `django-csp` (aprobado por el dueño, S18) | Dependencia nueva |
| 3.16.0 | T7: aviso opcional por WhatsApp con el número y el enlace del pedido | — |
| 3.17.0 | T8: README, esta guía y prueba en staging | — |

## 6. Cómo se prueba antes de producción

1. Cada tarea se fusiona a `main` con el CI en verde.
2. Staging (`https://danstore-staging.onrender.com`) se despliega solo desde `main`.
3. Se recorre la lista de abajo y recién entonces se hace **Manual Deploy** en producción.

### Lista de staging (a mano)

- [ ] Pedido completo en un celular de **400 px de ancho**: elegir productos, datos, entrega, confirmar, subir comprobante.
- [ ] **Dos pedidos simultáneos** no repiten número de factura (solo se prueba en PostgreSQL; SQLite no bloquea filas).
- [ ] Confirmar el pago y comprobar que el **stock baja una sola vez**; anular y comprobar que vuelve.
- [ ] Pedido en efectivo al retirar: aceptar, avanzar y marcar entregado.
- [ ] Botón "Avisar por WhatsApp" abre `wa.me` con el número del negocio y el enlace del pedido; sin número configurado no aparece.
- [ ] Pago sandbox de cada pasarela de la rama de suscripción (`fix/verificar-pagos-suscripcion`), si esa rama ya está fusionada.
- [ ] Revisar la URL de staging en securityheaders.com; después de mirar la consola del navegador sin errores de CSP, poner `CSP_REPORT_ONLY=False`.
- [ ] **Una persona que no lo programó** hace el recorrido completo.

### Notas de despliegue

- Ejecuta `migrate` **antes** de cambiar el código: `ventas` 0012–0016 y `empresas` 0026–0027. Si el código viejo crea una venta entre `ventas` 0013 y 0014, la 0014 falla.
- La rama `fix/verificar-pagos-suscripcion` también crea `empresas` 0026 (`pago_suscripcion`). Al fusionar la segunda rama hace falta una **migración de unión** (`makemigrations --merge`) antes de desplegar.
- Variable nueva: `CSP_REPORT_ONLY` (por defecto `True`: la política solo reporta y no bloquea). Dependencia nueva: `django-csp==4.0`.

### Riesgos abiertos

- La CSP lleva `'unsafe-inline'` en scripts y estilos (hay plantillas con `<script>` y `onclick=` en línea): es una tarea aparte.
- `saas_eliminar_registro` borra un pedido sin devolver su stock, y el superadmin puede editar los detalles de un pedido pagado desde el admin.
- La concurrencia real (números de factura, stock) solo se prueba en PostgreSQL, en staging.
- El comprobante guardado es una copia re-codificada (calidad 90), y su URL de Cloudinary es pública si se conoce el uuid.
- Un tamaño de subida enorme lo corta Cloudflare, no Django (CSRF lee el cuerpo antes).
- La lista de rangos de Cloudflare está fija en `tiendita_project/utils.py`.

**Criterio de aceptación de la guía:** dado un pedido con subtotal de $5,00, cuando el cliente sube su comprobante, el pedido queda en `pendiente_pago` y el dueño lo ve en su panel con la imagen. Con un toque pasa a `pagado`.

## 7. Decisiones pendientes del dueño

- **Pasar `CSP_REPORT_ONLY=False`** cuando staging no muestre errores de CSP en la consola.

Resueltas: `django-csp` aprobado (S18) y fijado en `requirements.txt`; el envío y los otros gastos **no llevan IVA**, y los precios de mostrador y de la tienda se guardan sin IVA.

## 8. Fuera de alcance

Factura electrónica autorizada por el SRI (Sprint 9, con proveedor externo), cobro en efectivo a domicilio, avisos automáticos por WhatsApp Cloud API (Sprint 2; el botón "Avisar por WhatsApp" es solo un enlace `wa.me` que toca el cliente) y el asistente de IA (Sprints 3 y 4).
