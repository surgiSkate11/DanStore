# Fase 2: asistente de IA para WhatsApp (preparado, sin activar)

Rama `feat/fase2-asistente-preparado` (worktree `.worktrees/fase2-asistente`), desde `main` 04dc45b.
Base de diseño: `odd/diagnostico/agente-1-asistente-ia.md` (costos verificados el 2026-12-11).

## Specs

- S1: "No activar ni gastar nada todavía."
- S2: "Módulo separado, activable por plan o como adicional, controlado con un interruptor por empresa."
- S3: "Interfaz o adaptador para el proveedor de IA y para WhatsApp, de modo que se pueda cambiar de proveedor."
- S4: "Modelos para configuración de IA por empresa y registro de consumo (tokens, costo diario y mensual, límites por plan)."
- S5: "Webhook de WhatsApp con verificación de firma, sin activar."
- S6: "Configuración guiada: preguntas con opciones comunes y respuestas que carga el dueño."
- S7: "Objetivo de costos: usar botones y listas de WhatsApp para menús y opciones comunes, respuestas guardadas para preguntas frecuentes, y la IA solo para texto libre."
- S8: "Entregable: documento corto con arquitectura, costos estimados (IA + mensajes de WhatsApp) y lo que falta para activarlo."
- S9 (límites de esta sesión): no tocar `empresas/models.py` ni `tiendita_project/settings.py` (los tocan Lote 3 y Lote 0). Configuración por `.env` leída en `asistente/conf.py`.

## Tasks

- T1 · S2, S4, S6, S9 · modelos (ConfigAsistente, LimiteAsistentePlan, RespuestaGuardada, MensajeRecibido, ConsumoIA), migración, cuota y guía · commit: 1150905 + ff68f6e (admin solo superadmin)
- T2 · S3, S7 · adaptador de IA (interfaz, falso, Gemini sin activar) y botones/listas en el adaptador de WhatsApp · commit: 08e6b70
- T3 · S1, S5, S7 · motor de conversación y webhook con firma (apagado por defecto) · commit: 931d13c
- T4 · S8 · documento de arquitectura, costos y activación · commit: este commit (docs/Asistente IA por WhatsApp — arquitectura y activación.md)

## Log

- L1 (pedido original, literal, Fase 2): "Fase 2: Asistente de IA para WhatsApp (solo dejar preparado)
 - No activar ni gastar nada todavía.
 - Diseña la arquitectura para integrarlo después sin reescribir nada:
     - Módulo separado, activable por plan o como adicional, controlado con un interruptor por empresa.
     - Interfaz o adaptador para el proveedor de IA y para WhatsApp, de modo que se pueda cambiar de proveedor.
     - Modelos para configuración de IA por empresa y registro de consumo (tokens, costo diario y mensual, límites por plan).
     - Webhook de WhatsApp con verificación de firma, sin activar.
     - Configuración guiada: preguntas con opciones comunes y respuestas que carga el dueño.
 - Objetivo de costos: usar botones y listas de WhatsApp para menús y opciones comunes, respuestas guardadas para preguntas frecuentes, y la IA solo para texto libre.
 - Entregable: documento corto con arquitectura, costos estimados (IA + mensajes de WhatsApp) y lo que falta para activarlo."
- L2 (decisión del dueño, 2026-12-12): "Fase 2 ya; Fase 1 al cerrar el Lote 3" y Fase 3 "Cuenta por empresa".
- L3: Engram no disponible en esta sesión (HTTP 404 del contrato); no hay espejo en memoria.
- L4: T3 RED no observado antes del código; compensado con mutación (firma_valida -> True hace fallar 2 pruebas). Slice > 400 líneas: 4 commits de unidades separadas para revisar por commit.
- L5: verificación independiente (gentle-ai-verify): sin bloqueadores de seguridad; defectos 1-5 (500 y mensaje perdido, firma no ASCII, payloads raros, tokens no numéricos, phone_number_id duplicado) corregidos con pruebas RED->GREEN en 8c07120. Suite completa: 1164 pruebas, 1 falla de MigracionesAlDia por correr durante la edición previa a 0004; re-corrida sobre el estado final: OK (137) y makemigrations --check sin cambios.
