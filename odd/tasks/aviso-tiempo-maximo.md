# Aviso por WhatsApp: tiempo máximo dentro de la petición

El aviso al dueño (Sprint 2, 4.3) puede tardar más de lo que gunicorn permite y romper la respuesta. Rama `fix/aviso-tiempo-maximo` desde `main` (56d7ce8).

## Specs
- S1 (H1b, documento del Sprint 2): "*Dado* un negocio sin canal de WhatsApp configurado, *cuando* se confirma un pago, *entonces* el pedido se confirma igual y el fallo del aviso queda registrado."
- S2 (sección 8): "**Envío del aviso:** directo con reintento (hasta 3 intentos)."
- S3 (defecto D1 de la verificación): el peor caso es 3 × `TIMEOUT_SEGUNDOS=10` (`asistente/adaptadores/whatsapp.py:15`) + 3 s de pausas ≈ 33 s, síncrono en la petición. Gunicorn corta a 30 s (`Procfile` sin `--timeout`). Resultado: el dueño ve un error aunque el pago se confirmó, y no queda `AvisoPedido`. Regla: el envío completo (intentos + pausas) termina en ≤ 15 s y, si se agota, registra el fallo.
- S4 (test pedido por el verificador): "test_confirmar_dos_veces_solo_avisa_una_vez": confirmar dos veces el mismo pedido deja 1 mensaje enviado y 1 `AvisoPedido`.
- S5 (defecto D2): `CanalWhatsAppAdmin` sin `sensitive_post_parameters('token_nuevo')`. El token no debe poder aparecer en una página de error.

## Tasks
- T1 [S1-S5] Presupuesto de tiempo del aviso, timeout del adaptador, test de doble confirmación y POST sensible en el admin. Route: worker. Hecho.

## Log
- L1: Pedido del usuario: "hazlo tu mismo" (en lugar de asignárselo al agente 2).
- L2: Worker: T1 hecho. RED observado. `test asistente` da 79 OK. La primera corrida de `asistente ventas` dio 494 con solo 2 fallos, en tests de admin (tupla contra lista), que se corrigieron. Con timeouts de 5 s el presupuesto permite 2 intentos (11 s); con fallos rápidos, 3. El parent volvió a correr `test asistente`.
