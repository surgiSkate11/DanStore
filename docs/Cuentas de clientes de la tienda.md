# Cuentas de clientes de la tienda en línea

Cada tienda (empresa) tiene sus propias cuentas de clientes. Una cuenta de cliente **no es un usuario del sistema**:
- nunca entra al panel ni toca `request.user`;
- su sesión queda limitada a esa tienda.

El personal (`User` + `UserProfile.empresa`) y los clientes (`CuentaCliente.empresa`) son modelos distintos.

## Quién crea la cuenta: el sistema, automáticamente

**No hay registro libre en la tienda** y el cajero **no tiene que hacer nada extra**:

1. **Cuándo se crea.** La cuenta del cliente en la tienda se crea **sola** en dos momentos:
   - cuando el cajero registra un cliente con cédula, en **Clientes → Nuevo cliente**;
   - cuando le vende a un cliente con cédula, incluso si lo crea en ese momento desde la venta.

   Solo pasa si el plan incluye la tienda y no es consumidor final. El usuario es la **cédula**.
2. **Sin duplicados.** La base de datos exige **una sola cuenta por cédula** y una por correo en cada tienda. La cédula se normaliza: mayúsculas, sin espacios ni guiones.
3. **Entrega.** La factura trae las instrucciones:
   - "Ingresa en `<tienda>/ingresar/`";
   - "Usuario: tu número de cédula";
   - "Clave temporal: `K7QM-2XPA`".
4. **Primer acceso.** El cliente entra con su cédula y la clave temporal, y el sistema le pide **crear su propia contraseña** antes de dejarlo pasar.
5. **Accesos siguientes.** Entra con su **cédula o correo** y su contraseña. El login es solo el formulario. Solo ve los productos, precios y promociones de esa tienda.

### Cuándo se genera una clave temporal (y cuándo no)

| Situación de la cuenta | Al registrar o venderle |
| --- | --- |
| No tiene cuenta | Se crea la cuenta con una clave temporal |
| Pendiente, clave vigente | Se reutiliza **la misma** clave: todas sus facturas de esa semana muestran la misma |
| Pendiente, clave vencida | Se genera una nueva |
| **Activa** (ya creó su contraseña) | **Nunca** se genera una clave. La factura no trae nada |
| Desactivada | No se toca |

Si el cliente entra con su contraseña y tenía pendiente una clave de recuperación, esa clave **se anula sola**.

## Por qué una clave temporal y no una contraseña impresa

La guía de seguridad OWASP (ASVS 2.5.1) pide no entregar en texto claro un secreto inicial que generó el sistema. La factura se reimprime, se fotografía y la ve el cajero. Por eso la clave temporal:

- sirve **una sola vez** y **vence en 7 días**;
- solo permite **crear la contraseña**: con ella sola no se entra a la cuenta;
- se guarda **cifrada** y nunca se escribe en la auditoría ni en los registros;
- se anula con **5 intentos fallidos**, y además hay un límite de 10 intentos por minuto por IP;
- deja de mostrarse en la factura y en sus reimpresiones apenas se usa;
- está hecha de 8 caracteres sin los que se confunden al imprimirlos (0/O, 1/I/L).

**La cédula como usuario:**
- Es un identificador, no un secreto.
- El ingreso responde siempre "Usuario o contraseña incorrectos.", así no revela qué cédulas tienen cuenta.
- Es un dato personal protegido por la Ley Orgánica de Protección de Datos Personales: se trata con el mismo cuidado que en la factura.

## Gestión y recuperación (lo hace el personal)

La ficha del cliente muestra el estado de su cuenta y las acciones disponibles:

| Estado | Acciones |
| --- | --- |
| Sin cuenta (clientes anteriores a esta función) | **Crear acceso a la tienda** |
| Pendiente de activar (o con la clave vencida) | **Clave temporal nueva** (anula la anterior) |
| Cuenta activa | **Clave temporal nueva**, para recuperar el acceso |
| Cualquier estado con cuenta | **Desactivar / Reactivar acceso** |

**Recuperar el acceso:** si el cliente olvidó su contraseña, la pide en caja.
- La clave temporal nueva le permite crear otra contraseña.
- **La contraseña actual sigue sirviendo hasta que use la temporal**, así nadie puede dejarlo afuera pidiendo claves.
- Cada alta, recuperación, desactivación y reactivación queda en la **auditoría**, sin la clave.

## Permisos y aislamiento

- **Dar acceso y emitir una clave temporal:** permiso para crear clientes, más el módulo tienda en el plan.
- **Desactivar o reactivar:** permiso para editar clientes.
- **Alcance:** solo clientes de la propia empresa. Pedir un cliente de otra empresa da 404.
- **Claves de otras tiendas:** una clave temporal o una cuenta de la tienda A no sirve en la tienda B.
- **Consumidor final:** no puede tener cuenta.
- **Correo de la ficha `Cliente`:** no se copia a la cuenta, porque esa ficha se comparte entre empresas.

## Pendiente

- Mandar la clave temporal por WhatsApp (enlace `wa.me`, gratis) además de imprimirla.
- Recuperar la contraseña por correo, sin pasar por caja, para los clientes que agregaron su correo.
