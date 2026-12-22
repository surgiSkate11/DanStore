# Datos personales (LOPDP)

Qué hace el sistema hoy con los datos de los clientes de la tienda en línea (Tienda T3 y T4). **Texto base: revísalo con tu abogado** antes de publicarlo; no es asesoría legal.

## Lo que el sistema ya hace

- **Registro propio** (`/tienda/<slug>/registro/`): nombre, teléfono, correo y contraseña (mínimo 8 caracteres); la cédula es opcional. La cuenta queda pendiente hasta confirmar el código de 6 dígitos que llega al correo (vence en 30 minutos, 5 intentos). Sin SMS ni servicios de pago.
- **Compra como invitado primero**: las tiendas nuevas no exigen cuenta. Tras el pedido se ofrece «Guardar mis datos para la próxima»; al activar la cuenta ese pedido (el de la misma sesión y la misma tienda) se liga a ella.
- **Consentimiento** (`ConsentimientoCliente`): casilla de términos y privacidad obligatoria y nunca premarcada; casilla aparte y opcional para promociones y sorteos (guarda dos finalidades: `promociones` y `sorteos_ranking`). Cada consentimiento guarda versión del texto, fecha e IP. El historial solo se agrega; revocar marca la fecha.
- **Páginas públicas** `/tienda/<slug>/privacidad/` y `/tienda/<slug>/terminos/`, con el nombre del negocio como responsable, finalidades, datos, terceros, derechos y contacto (WhatsApp del negocio). Enlazadas en el pie de la tienda. La versión vigente está en `clientes/consentimientos.py` (`VERSION_TEXTOS`): súbela cuando cambien los textos.
- **Derechos en «Mi cuenta»**: corregir nombre y teléfono; cambiar el correo (pide código nuevo); otorgar o revocar promociones y sorteos; **Descargar mis datos** (JSON con la cuenta, consentimientos y pedidos de esa tienda); **Eliminar mi cuenta** (escribiendo ELIMINAR).
- **Eliminar = anonimizar**: nombre → «Cliente eliminado»; se borran correo, teléfono, cédula, contraseña, códigos y huella del dispositivo; la cuenta queda inactiva y se cierra la sesión. Las ventas se conservan (contabilidad). Se audita sin datos personales (`cuenta_cliente_eliminada`, `cuenta_cliente_datos_descargados`).
- **Aislamiento**: todo se filtra por empresa; la misma persona tiene cuentas y consentimientos separados en cada tienda.
- **Seguridad**: contraseñas con hash; códigos cifrados; límite de intentos por IP en registro, ingreso y «Mi cuenta»; no se guardan datos de tarjetas.

## Lo que debe revisar un abogado

1. Textos de privacidad y términos (bases legales, plazos de conservación, derechos y vía de reclamo ante la autoridad de protección de datos).
2. Si la dirección IP del consentimiento y la huella del dispositivo de referidos requieren mención específica.
3. Conservación de pedidos y facturas tras eliminar la cuenta: las ventas guardan nombre, teléfono y cédula del comprador como respaldo contable (`Venta.nombre_cliente`, `telefono_contacto`, `ruc_cliente`) y la ficha `Cliente` para facturar no se borra.
4. Proveedores que tratan datos (hosting, Cloudinary, correo): contratos o condiciones y transferencia internacional.
5. Menores de edad y cuentas de personas fallecidas.
6. Quién atiende las solicitudes que llegan por WhatsApp (plazos de respuesta) y si hace falta un delegado de protección de datos.
7. El historial de consentimientos se conserva al eliminar la cuenta (como prueba): confirmar que es admisible.

## Pendiente (no incluido)

- Aviso a la autoridad ante una brecha de seguridad.
- Retención automática de ventas antiguas y borrado de cuentas inactivas.
- Datos personales en pedidos de tienda creados antes de esta versión (no tienen consentimiento registrado).
