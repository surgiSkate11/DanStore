# Tiendas pulidas: compra robusta y cuenta del cliente (bloque 1, solo opciones gratuitas)

Ramas: `feat/compra-robusta` (desde integracion/entrega-final) y `feat/cuenta-cliente` (desde feat/referidos, porque reusa la verificación por correo y «Mi cuenta"). Propuesta: `odd/propuestas/etapa-cliente-mega-sistema.md` (en la raíz del repo principal).

## Specs

- S1 (gratuito): "hoy en día las empresas solo utilizan cosas gratuitas. Por ejemplo, se utiliza el envío de correos para evitar SMS y costos. Asimismo, se evita el uso de PayPhone u otros medios para evitar esos problemas de pago" "si cuesta, entonces se lo evita. Se busca las mejores opciones efectivas y gratuitas que funcionen y sean fáciles de utilizar". Nada de SMS, PayPhone ni proveedores pagos.
- S2 (registro): "En la tienda online las credenciales las genera el sistema desde el comprobante y el cliente no puede registrarse solo. Esta etapa se centra en el cliente." "Recomendado: compra como invitado, destacada como primera opción, y crear la cuenta al final. Pedir solo nombre, teléfono y ubicación; marcar campos opcionales; una columna; errores claros; reglas de contraseña mínimas." Decisión del padre: el cliente se registra solo con verificación por código al correo (gratis); al terminar una compra como invitado se ofrece «Guardar mis datos» (crea la cuenta con lo ya escrito + correo + código). Las cuentas creadas en caja siguen igual.
- S3 (robustez de pago y pedido): "Nunca guardes datos de tarjetas. Valida precio, stock y monto en el servidor, evita pedidos o cobros duplicados y registra cada cambio de estado." "forma clara de cancelar o reclamar". Pagos gratuitos: transferencia o QR con comprobante, que el negocio confirma; efectivo.
- S4 (LOPDP): "Consentimiento demostrable y específico, sin casillas premarcadas; uno aparte para promociones o sorteos; que se pueda revocar." "Pedir solo los datos necesarios; permitir acceso, corrección y eliminación." "registros de auditoría".
- S5 (SRI): "Pide cédula o RUC solo cuando haga falta."
- S6: "Prioriza una interfaz moderna, intuitiva, rápida y fácil de utilizar, especialmente desde dispositivos móviles." "No modifiques los procesos que ya funcionan correctamente." Textos en español, toasts, filtrar por empresa, sin dependencias nuevas.

## Tasks

- T1 · S3, S1 · rama feat/compra-robusta: pedido sin duplicados (clave de envío), monto declarado vs total, el cliente cancela antes de la confirmación, reclamo simple, QR de pago del negocio (imagen) · commit: 8c9e1cf, f9d2a57, f3c78f3, fe3a619, e3d1d49
- T2 · S5 · rama feat/compra-robusta: cédula/RUC con dígito verificador, pedida solo si hace falta · commit: ver Log L4
- T3 · S2, S1 · rama feat/cuenta-cliente: registro libre con código al correo e invitado primero + «Guardar mis datos» · commit: 68edfd6 (registro, T3a), 2f1e082 (invitado primero, guardar datos, crear cuenta) · HECHO
- T4 · S4 · rama feat/cuenta-cliente: consentimientos, política y términos, descargar y eliminar mis datos · commit: f253c76 (modelo), 5f2fe64 (páginas), 68edfd6 (casillas), c89ab40 (Mi cuenta), doc `docs/Datos personales (LOPDP).md` · HECHO
- Fuera: ubicación con pin y direcciones (P2, sesión 01a26d7c-07c5), reseñas (P3), mega sistema (después de pulir tiendas; interruptor del superadmin en la lista de negocios).

## Log

- L1 (2026-12-21, dueño): "Quiero que tengas en cuenta que hoy en día las empresas solo utilizan cosas gratuitas ... si cuesta, entonces se lo evita ... la tiendita podría incluirse en el mega sistema, decisión del administrador ... él puede activar o desactivar el acceso al mega sistema, que aún no lo hemos desarrollado, que sería prácticamente un template con todas las tiendas, pero por ahora terminemos con todas las funcionalidades que faltaban para dejar pulidas todas las tiendas y empezamos con ese mega sistema, así que avancemos rápido."
- L2: diagnóstico (odd/propuestas/etapa-cliente-mega-sistema.md): doble envío crea dos pedidos; monto_declarado no se compara; el cliente no puede cancelar; sin reclamos; cédula sin dígito verificador; exige_cuenta=True por defecto sin registro; sin consentimientos, política ni borrado de datos.
- L3 (2026-12-21, dueño): se omite el selector PayPal sandbox/live (en Ecuador casi no se usa PayPal); no se hace.
- L4: T2 hecha (S5, S6): `clientes/validadores.py` (cédula módulo 10; RUC natural, sociedad privada y pública; 9999999999999 y 9999999999 siguen válidos), usado en `ClienteForm` y en el formulario del pedido de la tienda. Error: «La cédula o RUC no es válido». Se pide solo si hace falta (opcional bajo USD 50, obligatoria sobre eso, como antes). Un cliente ya guardado puede editarse sin cambiar su número. Fixtures corregidos: 3 números en 2 archivos.
- L5 (2026-12-21, cuenta-cliente): T3 y T4 hechas. El registro libre deja la cuenta pendiente (`pendiente_verificacion`, inactiva) hasta el código del correo; la invitación (R1b) comparte `clientes.registro.crear_cuenta_de_registro` pero crea la cuenta activa (sus pruebas lo exigen). `exige_cuenta` nuevo por defecto False (migración 0037, no cambia filas existentes). Consentimientos: una casilla opcional otorga `promociones` y `sorteos_ranking` juntas. Pendiente del dueño: revisión legal de los textos (ver docs/Datos personales (LOPDP).md).
