# Etapa centrada en el cliente y mega sistema — diagnóstico y propuesta (2026-12-21, sin aprobar)

Estado: propuesta para decisión del dueño. No programar hasta su aprobación. Fuente del código: rama `integracion/entrega-final` (+ ramas en curso referidos, pulido, P2, P3). Verificación externa: ficha de Al Vuelo en Google Play, ficha de Rappi en Google Play, documentación oficial de PayPhone, políticas de uso de Nominatim y de mosaicos de OSM, página de facturación del SRI.

## Hallazgos del código que cambian el planteamiento
- No existe contra entrega a domicilio: el efectivo solo se acepta con retiro; a domicilio se paga por transferencia.
- No existe facturación electrónica SRI (solo factura PDF interna y tope de USD 50 para consumidor final).
- `PERMISSIONS_POLICY` bloquea la geolocalización (`geolocation=()` en settings) y no hay lat/lng en ningún modelo.
- Un doble envío del checkout crea dos pedidos (sin idempotencia) y `monto_declarado` no se compara con el total.
- `AjustesTienda.exige_cuenta=True` por defecto + sin registro libre = hoy solo compra quien ya pasó por caja.
- `RegistroAuditoria` exige empresa: el interruptor global necesita su propio registro.
- `UserProfile.negocio_tipo` solo tiene 5 rubros (ropa, tecnología, alimentos, servicios, otro): no alcanza para categorías de un directorio.
- Cédula, teléfono y dirección no están cifrados; no hay política de privacidad, términos ni consentimientos.
- Fuera de alcance pero urgente antes de vender: `empresas/pagos.py` usa PayPal `SandboxEnvironment` fijo para la suscripción.

## Verificado afuera
- Al Vuelo (Play, act. 9 dic 2026): comida, farmacia, súper y recados en Milagro y Naranjal; seguimiento en tiempo real; datos del repartidor. Reseñas recientes se quejan de tarifa de servicio y recargos por noche o clima («por un plato de $5 me salió $9.80»). No confirmado: si recarga el precio del producto, si tiene reseñas por negocio o lealtad.
- Rappi (Play): multirrubro, seguimiento, Rappi Pro (envío gratis por suscripción). Tarifas no visibles.
- PayPhone: 5 % + IVA sin mensualidad; botón exige confirmar desde el servidor en 5 min o reversa; el comercio no recibe datos de tarjeta; los links de pago no notifican al sistema.
- Nominatim público: 1 consulta/s por aplicación, User-Agent propio, caché obligatoria, autocompletado prohibido. Mosaicos OSM: sin SLA, atribución visible, pueden cortar sin aviso.
- No confirmado: tarifas de Deuna para comercios; transmisión inmediata del SRI desde ene-2026 (la página cita la resolución NAC-DGERCGC24-00000035 sin el plazo); tope de USD 50 en la página del SRI.

## Propuesta resumida (detalle en la conversación)
- Posicionamiento: «el precio del negocio, sin recargo de plataforma» + stock real + historial unificado local/online + lealtad del propio negocio (cupones, referidos, sorteos) + retiro sin costo + pago directo al negocio.
- Cuenta: invitado primero (nombre, teléfono, ubicación); crear cuenta al final con código por correo (ya existe en referidos); cuenta global `Comprador` que enlaza `CuentaCliente` por negocio al primer pedido con consentimiento; cada negocio solo ve su `CuentaCliente` y sus pedidos.
- Ubicación: Leaflet alojado en static/vendor + mosaicos OSM al inicio, GPS del navegador (abrir `geolocation=(self)`), pin movible, referencia; sin geocodificación inversa; guardar lat/lng en dirección guardada (P2) y en la empresa.
- Entrega/riesgo: contra entrega activable por negocio, tope para cliente nuevo que sube con entregas exitosas, confirmación antes de despachar, código de entrega de 4 dígitos, registro de rechazos con revisión manual («pedir anticipo», nunca bloqueo automático); estado nuevo «rechazado en la entrega».
- Pagos: idempotencia del pedido y monto declarado vs total ya; PayPhone por negocio (su token cifrado) después; Deuna como QR del negocio + comprobante.
- LOPDP: política y términos versionados, modelo de consentimiento (finalidad, versión, fecha, IP, revocado_en), sin casillas premarcadas, promociones/sorteos aparte, «descargar mis datos» y «eliminar mi cuenta» (anonimiza, conserva ventas por obligación contable), registro de terceros, protocolo de filtración 5 días.
- Interruptor: `Empresa.en_mega_sistema` + modelo global `CambioPlataforma` (quién, cuándo, valor, motivo); exige módulo tienda y acceso activo; directorio con categoría nueva y cercanía por lat/lng del negocio.
- Bloque 1 (primer cliente): integrar P1/P2/P3/referidos; invitado + cuenta al final; idempotencia + monto; cancelar antes de confirmar; LOPDP mínimo; ubicación con pin; arreglar PayPal sandbox. Bloque 2: mega sistema (cuenta global, directorio, interruptor, cercanía, comparar), contra entrega con topes, PayPhone, avisos por WhatsApp, favoritos, facturación electrónica.
