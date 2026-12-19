# Asistente de IA por WhatsApp: arquitectura, costos y activación

Estado: **preparado y apagado**. No llama a Meta ni a la IA y no gasta nada hasta que se activen las variables de la sección 4.
Precios verificados el 2026-12-11; confirmalos antes de fijar los planes, porque Meta y Google los cambian cada trimestre.
El análisis completo está en `odd/diagnostico/agente-1-asistente-ia.md`.

## 1. Arquitectura

```
Meta (WhatsApp) ──POST firmado──> asistente/views.py (webhook)
                                    │ verifica la firma, identifica la empresa por phone_number_id
                                    │ y descarta los reintentos (wamid único)
                                    v
                                  asistente/motor.py
                                    1. saludo        -> menú con botones o lista     (sin IA)
                                    2. botón o clave -> respuesta guardada           (sin IA)
                                    3. texto libre   -> IA, si hay cuota             (registra el consumo)
                                    4. sin IA        -> "te paso con una persona" + menú
                                    v
                  adaptadores/whatsapp.py           adaptadores/ia.py
                  (Cloud API, Falso)                (IADesactivada, IAFalsa, GeminiAPI)
```

| Pieza | Archivo | Para cambiar de proveedor |
| --- | --- | --- |
| Canal WhatsApp | `adaptadores/whatsapp.py`: `enviar_texto`, `enviar_plantilla`, `enviar_botones`, `enviar_lista` | Escribir otra subclase de `AdaptadorWhatsApp` y apuntarle `WHATSAPP_ADAPTADOR` |
| Proveedor de IA | `adaptadores/ia.py`: `generar(sistema, mensaje, esquema)` → `RespuestaIA` | Escribir otra subclase de `ProveedorIA` y apuntarle `ASISTENTE_IA_PROVEEDOR` |
| Motor | `motor.py` | No cambia: es nuestro y aplica las reglas del negocio |

**Modelos (`asistente/models.py`):**
- `ConfigAsistente`: uno por empresa.
  - `habilitado` es el **interruptor por empresa**.
  - `origen` indica si viene incluido en el plan o como adicional.
  - Guarda también el modo, el tono, el saludo, el número para derivar y los límites propios del adicional.
- `LimiteAsistentePlan`: qué incluye cada plan. Tiene `incluye_asistente`, conversaciones al mes, tokens al día y al mes, y el tope de gasto en US$. Es un modelo propio, así que no toca `empresas.Plan`.
- `RespuestaGuardada`: las respuestas que carga el dueño. Las que tienen `en_menu` se muestran como botones o filas de la lista.
- `MensajeRecibido`: cada mensaje que entra. El `wamid` es único, para no contestar dos veces.
- `ConsumoIA`: cada llamada a la IA, con tokens, costo estimado, duración y resultado. `cuota.consumo_hoy` y `cuota.consumo_mes` suman por empresa.

**Cuándo atiende una empresa.** Se tienen que cumplir las cuatro condiciones a la vez:
1. Está encendido el interruptor global `ASISTENTE_ACTIVO`.
2. `habilitado` vale verdadero.
3. El plan incluye el asistente o la empresa lo contrató como adicional.
4. La suscripción está vigente.

**Cuándo usa la IA.** Además de lo anterior, el dueño tiene que permitirla y la empresa tiene que estar bajo sus tres límites: tokens del día, tokens del mes y gasto del mes. Si no hay límites cargados, el resultado es "sin IA", así que **por defecto no se gasta nada**.

**Configuración guiada (`asistente/guia.py`).** Son 6 preguntas, casi todas con opciones comunes:
- qué hace el asistente;
- el tono;
- el horario;
- las entregas;
- las formas de pago;
- el WhatsApp de una persona.

`aplicar_guia()` guarda la configuración y crea las respuestas base: Horario, Entregas, Formas de pago y Hablar con alguien. Se puede repetir sin problema y **nunca enciende el asistente**.

## 2. Seguridad del webhook

- La ruta es `/asistente/webhook/whatsapp/` y da **404** mientras `ASISTENTE_ACTIVO` no esté encendido.
- El GET de suscripción devuelve `hub.challenge` solo si `hub.verify_token` coincide. La comparación es de tiempo constante.
- El POST verifica `X-Hub-Signature-256`, que es un HMAC-SHA256 del cuerpo crudo hecho con el *app secret*.
  - Sin secreto o con una firma inválida, responde **403 y no guarda nada**.
  - Hay pruebas que lo cubren, y una mutación que anula la verificación hace fallar 2 de ellas.
- La empresa sale **solo** del `phone_number_id` del canal registrado. Todas las búsquedas filtran por esa empresa y la IA recibe solo los datos de esa empresa.
- La clave de la IA va en una cabecera, nunca en la URL, y se quita de los errores. El token de Meta sigue cifrado.

## 3. Costos estimados por empresa al mes

Supuestos:
- 4 respuestas por conversación;
- el 40 % de las respuestas usa IA;
- unos 2.000 tokens de entrada y 200 de salida por llamada (cerca de US$ 0,0008);
- Flash-Lite a US$ 0,25 por millón de tokens de entrada y US$ 1,50 por millón de salida;
- WhatsApp:
  - 1.000 respuestas de servicio gratis por número al mes;
  - después, US$ 0,0113 cada una;
  - las plantillas de utilidad, como el aviso al dueño, cuestan lo mismo, US$ 0,0113.

| Plan (ejemplo) | Conversaciones/mes | WhatsApp | Avisos al dueño | IA | **Total aprox.** |
| --- | --- | --- | --- | --- | --- |
| Básico | 150 | US$ 0 | 0,57 | 0,19 | **≈ US$ 0,80** |
| Pro | 500 | 11,30 | 2,26 | 0,64 | **≈ US$ 14** |
| Avanzado | 1.500 | 56,50 | 6,78 | 1,92 | **≈ US$ 65** |

**Lectura.** La IA es barata: **lo que cuesta son los mensajes de WhatsApp** después de los 1.000 gratis. Por eso conviene:
- limitar el plan por **conversaciones al mes**, no solo por tokens;
- responder completo en **un** mensaje;
- usar botones y respuestas guardadas, que ahorran tokens, aunque no ahorran mensajes.

## 4. Qué falta para activarlo

**Decisiones del dueño:**
1. Clave de la plataforma en el plan pago de Google, con tope de presupuesto. Recomiendo empezar con US$ 20 al mes. Usar el plan gratuito solo para desarrollo, porque Google usa esos datos.
2. Qué planes incluyen el asistente, con qué límites (cargarlos en `LimiteAsistentePlan`) y el precio del adicional.
3. Si en la primera versión solo atiende consultas o también toma pedidos. Tomar pedidos depende de la Fase 1.

**Trabajo técnico pendiente:**
1. **Procesar en segundo plano.** Meta pide responder en menos de 2 s, pero hoy el webhook atiende en línea y la IA puede tardar hasta 8 s. Antes de activarlo hace falta una cola: Render Background Worker con una tabla de pendientes, o Django-Q o Celery (la dependencia se consulta antes de agregarla).
2. **Pantalla del dueño.** Hay que hacer la guía, las respuestas guardadas, el interruptor y el panel de consumo con una barra contra el límite. Hoy todo se administra desde el admin del superadmin.
3. **Pedidos por IA.** Usar `motor.ESQUEMA_PEDIDO`: el sistema valida catálogo, stock y precios y crea el pedido con el flujo de la Fase 1. La IA nunca pone precios.
4. **Ventana de 24 h.** Fuera de ella, solo se puede escribir con plantillas aprobadas por Meta.
5. **Conteo de conversaciones y mensajes enviados** para el límite mensual. Hoy se cuentan los tokens y el gasto.

**Configuración en Render (variables de entorno):**

| Variable | Valor |
| --- | --- |
| `ASISTENTE_ACTIVO` | `True` |
| `WHATSAPP_APP_SECRET` | *App secret* de la app de Meta |
| `WHATSAPP_VERIFY_TOKEN` | Texto al azar, el mismo que se carga en Meta |
| `ASISTENTE_IA_PROVEEDOR` | `asistente.adaptadores.ia.GeminiAPI` |
| `GEMINI_API_KEY` | Clave del plan pago |
| `ASISTENTE_IA_MODELO` | Modelo Flash-Lite vigente |
| `IA_PRECIO_ENTRADA_MTOK` / `IA_PRECIO_SALIDA_MTOK` | Tarifa vigente, para estimar el costo |

**En Meta:**
1. Suscribir el webhook a `https://<dominio>/asistente/webhook/whatsapp/` con el campo `messages`.
2. Cargar el `CanalWhatsApp` de la empresa.
3. Aplicar la guía.
4. Encender `habilitado`.
