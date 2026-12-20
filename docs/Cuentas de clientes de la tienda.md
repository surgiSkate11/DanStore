# Cuentas de clientes de la tienda en línea

Cada tienda (empresa) tiene sus propias cuentas de clientes. Una cuenta de cliente **no es un usuario del sistema**: nunca entra al panel, y la sesión queda limitada a esa tienda.

## Dos formas de crear la cuenta

| | Registro en la tienda | Alta por el cajero |
| --- | --- | --- |
| Quién la crea | El cliente, en `/tienda/<slug>/registrarse/` | El cajero, con **Dar acceso a la tienda** en la ficha del cliente o en el detalle de una venta |
| Datos | Nombre, teléfono, cédula, correo y contraseña | Nombre, teléfono y cédula, tomados de la ficha. El correo es opcional |
| Contraseña | La elige el cliente | **Ninguna.** Se genera un código de activación |
| Cómo entra después | Con su cédula o su correo y la contraseña | Activa en `/tienda/<slug>/activar/` con cédula + código, crea su contraseña y queda dentro |

**Sin duplicados.** La base de datos exige una sola cuenta por **cédula** y una sola por **correo** en cada tienda. Las dos formas de registro usan esa misma regla:
- Si el cliente intenta registrarse con una cédula que el cajero ya cargó, se le pide activar esa cuenta con el código de su factura o pedir uno nuevo en caja.
- Si el cajero da acceso a alguien que ya tiene una cuenta activa, no se crea otra y **no se cambia su contraseña**. Cambiarla sería tomar el control de una cuenta ajena.

## Por qué un código de activación y no una contraseña impresa

La guía de seguridad OWASP (ASVS 2.5.1) pide que un secreto inicial generado por el sistema no se entregue en texto claro. La factura se reimprime, se fotografía y la ve el cajero. Por eso no lleva ninguna contraseña. Lleva solo esto:

- la dirección para activar la cuenta;
- "Usuario: tu número de cédula";
- un **código de activación** de 8 caracteres (`K7QM-2XPA`). Al imprimirlo se evitan los caracteres que se confunden, como 0/O y 1/I/L.

**Cómo funciona el código:**
- Sirve **una sola vez** y **vence en 7 días**.
- Solo permite crear la contraseña: no abre la cuenta por sí solo.
- Se guarda **cifrado**, igual que los tokens de WhatsApp, y nunca se escribe en la auditoría ni en los registros.
- Con **5 intentos fallidos** se anula y hay que pedir otro en caja. Además hay un límite de 10 intentos por minuto por IP.
- Una vez activada la cuenta, la factura y sus reimpresiones ya no muestran el código.

**La cédula como usuario es aceptable porque es un identificador, no un secreto:**
- El ingreso y la activación responden siempre con el mismo mensaje ("Usuario o contraseña incorrectos.", "La cédula o el código no son correctos, o el código venció."), así no revelan qué cédulas tienen cuenta.
- La cédula es un dato personal (Ley Orgánica de Protección de Datos Personales): se trata con el mismo cuidado que en la factura.

## Permisos y aislamiento

- **Quién puede dar acceso:** solo quien tiene permiso para **crear clientes**, y solo si el plan de la empresa incluye la **tienda**.
- **Qué clientes:** solo los de su propia empresa. El consumidor final no puede tener cuenta.
- **Auditoría:** cada alta queda registrada (`acceso_tienda`), sin el código.
- **Datos de otras empresas:** el correo de la ficha `Cliente` no se copia, porque esa ficha se comparte entre empresas por cédula.

## Pendiente

- Recuperar la contraseña por correo. Hoy, si un cliente con cuenta activa la olvida, no hay forma de recuperarla. Las cuentas sin activar siguen funcionando con un código nuevo que se pide en caja.
- Enviar el código por WhatsApp (enlace `wa.me`, gratis) además de imprimirlo.
