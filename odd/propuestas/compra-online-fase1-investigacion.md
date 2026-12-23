# Compra online DanStore — Fase 1: investigación (2026-12-23)

Encargo: "SEGUNDA CAPA: Compras online en DanStore (MegaTiendita + Tienditas)", Fase 1.
Fuente: agente investigador (solo lectura). [C] = comprobado en la fuente; [S] = supuesto o inferencia.
Límites: los buscadores gratuitos dieron 429 y varios sitios 403. Quedan flojas la comparación con Tiendanube/Takeaway/catálogo de WhatsApp y las quejas de Ecuador. Nadie recorrió Al Vuelo como comprador.

## Hallazgos

- **Al Vuelo!** (alvueloapp.com, Milagro/Naranjal) [C, ficha App Store]:
  - Muestra la dirección, la hora estimada y el total con envío antes de pedir.
  - El repartidor toma el pedido automáticamente y hay seguimiento con los datos del repartidor y el trayecto.
  - Tiene una app aparte para el comerciante ("Asociado Al Vuelo!").
  - No se sabe si permite comprar como invitado ni cuánto cobra de comisión [S: pide cuenta].
- **Shop Pay** [C, shopify.com 2017; el centro de ayuda actual solo por extracto]:
  - El comprador se identifica con correo o celular y un código de 6 dígitos (SMS, correo o passkey).
  - Con eso se precargan sus datos en cualquier tienda.
  - Es el modelo de referencia para "MegaTiendita precarga datos".
- **Rappi Ecuador** [C]: muestra el envío por km antes de pagar y usa repartidores propios. Su comisión de lista es 30 % + IVA [C, blog].
- **PedidosYa** [C, sitio de socios]: 12 % de comisión. Ninguna fuente documenta pedidos falsos en Ecuador.
- **Baymard (checkout)** [C]:
  - El abandono promedio es 70,22 %.
  - Las causas principales, sin contar a quienes solo miraban: costos extra 40 %, entrega lenta 20 %, desconfianza 19 %, **obligar a crear cuenta 18 %**, checkout largo 17 %, **no ver el total antes 12 %**.
  - Lo ideal son 12-14 elementos de formulario, con 7-8 campos.
  - Buenas prácticas: un solo campo de nombre completo, ocultar "Dirección 2" y ofrecer la cuenta **después** de comprar.
- **SRI** [C, Reglamento de Comprobantes, Art. 19 num. 1, reformado por el D.E. 586 (R.O. 3S 186, 10-nov-2022); copia actualizada al 09-feb-2024; ficha técnica v2.34 de jul-2026]:
  - Se puede facturar a "CONSUMIDOR FINAL" hasta USD 50, si el comprador no necesita sustentar costos, gastos o crédito de IVA.
  - Si el total supera USD 50, o el comprador lo pide, son obligatorios los nombres o la razón social y el RUC, cédula o pasaporte.
  - No se halló ningún cambio posterior [S: sigue vigente].
- **RIMPE, negocios populares** [C, sri.gob.ec/rimpe y preguntas frecuentes]:
  - Pueden emitir nota de venta o factura electrónica, con la leyenda "Negocio Popular – Régimen RIMPE".
  - La nota de venta no desglosa IVA ni da crédito tributario.
  - Si el comprador la pide, se emite por cualquier monto.
  - **Validar con un contador.**
- **Pedidos falsos con pago contra entrega** [C, como práctica, en blogs comerciales]:
  - Prácticas usadas: verificar el celular con un código, confirmar por WhatsApp, lista negra, tope para compradores nuevos y pago parcial.
  - El código por WhatsApp cuesta unos USD 0,0113 cada uno [C, en sitios de terceros]. No se halló el costo del SMS en Ecuador.

## Flujos candidatos (investigador) y ajuste del coordinador

- **A.** Invitado y confirmación manual (WhatsApp o llamada del negocio). Cuesta USD 0, pero por sí solo no frena los pedidos falsos.
- **B.** Celular verificado con un código (WhatsApp o SMS) que precarga los datos. Funciona como Shop Pay, pero es de pago.
- **C.** Cuenta obligatoria. **Descartado**: es la causa de abandono del 18 %.

**Ajuste del coordinador.** El dueño ya decidió usar **solo opciones gratuitas** (correo en vez de SMS). Por eso B, tal como está, queda fuera. Propuesta para la Fase 3:
- La **base es A**, como invitado: nombre completo, celular, entrega o retiro, ubicación con la herramienta existente (GPS, mapa o texto) y referencia. Se muestran el envío y el total antes de confirmar.
- La **precarga solo ocurre con una identidad verificada gratis**:
  - Con la sesión de MegaTiendita, que tiene el correo verificado.
  - Con un código enviado al correo (la infraestructura ya existe).
- **Un celular sin verificar no precarga datos**, tal como pide el encargo.
- **Antifraude gratis**:
  - Tope de monto en pago contra entrega para celulares nuevos en ese negocio.
  - Bloqueo por rechazos previos, por negocio.
  - Confirmación del negocio con el botón «Llamar» o «WhatsApp» (`wa.me`) en el panel.
  - Límite de pedidos por IP y celular.
- **Facturación**: "Consumidor final" hasta USD 50. Por encima, o si el comprador lo pide, se exigen nombre y cédula o RUC. Los datos de entrega se guardan siempre.
- Pasar a B (código por WhatsApp) solo si se mide fraude real y el dueño acepta el costo.

## Fuentes
- https://baymard.com/lists/cart-abandonment-rate
- https://baymard.com/blog/checkout-flow-average-form-fields
- https://www.sri.gob.ec/o/sri-portlet-biblioteca-alfresco-internet/descargar/fc9f2c55-fc0d-41d1-a834-797b202b4d11/Reglamento_comprobantes_ventaydc_ultima%20modificacion_09022024.pdf
- https://www.sri.gob.ec/rimpe
- https://apps.apple.com/us/app/al-vuelo-pide-a-domicilio/id1541445135
- https://alvueloapp.com/
- https://www.shopify.com/news/accelerate-checkout-with-shop-pay
- https://merchants.rappi.com/es-ec/unete-a-rappi
- https://socios.pedidosya.com.ec/es?countryIsoCode=EC&language=es
- https://fliok.com/ec/whatsapp-api-pricing
