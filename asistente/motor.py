"""Motor de conversación del asistente (Fase 2).

Orden de costo creciente (S7):
1. Saludo u opción "menú"  -> menú con botones o lista. Sin IA.
2. Botón/fila o palabra clave -> respuesta guardada del dueño. Sin IA.
3. Texto libre -> IA, solo si la empresa está bajo sus límites. Se registra el consumo.
4. Sin IA disponible o si falla -> se ofrece pasar con una persona y el menú. Nunca queda sin respuesta.

Aislamiento: todo se busca con `empresa=config.empresa`; la IA solo recibe datos de esa empresa.
Tomar pedidos por IA (modo "pedidos") queda para cuando exista el flujo de la Fase 1: la IA devolverá
JSON con ESQUEMA_PEDIDO y el sistema validará catálogo, stock y precios. La IA nunca pone precios.
"""
import time
from dataclasses import dataclass

from . import cuota
from .adaptadores.ia import ErrorIA, obtener_proveedor
from .models import RespuestaGuardada, normalizar_texto

SALUDOS = {'hola', 'buenas', 'buenos dias', 'buenas tardes', 'buenas noches', 'menu', 'inicio', 'opciones'}
ID_PERSONA = 'persona'
ID_MENU = 'menu'

ESQUEMA_PEDIDO = {
    'type': 'object',
    'properties': {
        'productos': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'id': {'type': 'integer'}, 'cantidad': {'type': 'integer'}}, 'required': ['id', 'cantidad']}},
        'entrega': {'type': 'string'},
        'notas': {'type': 'string'},
    },
    'required': ['productos'],
}


@dataclass
class Respuesta:
    tipo: str  # menu | guardada | ia | derivado
    texto: str
    botones: list = None  # [(id, título)] hasta 3
    filas: list = None    # [(id, título, descripción)] hasta 10


def _respuestas(config):
    return RespuestaGuardada.objects.filter(empresa=config.empresa, activa=True)


def _opciones_menu(config):
    return [(f'r{r.pk}', r.titulo) for r in _respuestas(config).filter(en_menu=True)[:9]]


def _con_menu(config, tipo, texto):
    opciones = _opciones_menu(config)
    if len(opciones) <= 2:
        return Respuesta(tipo, texto, botones=opciones + [(ID_PERSONA, 'Hablar con alguien')])
    return Respuesta(tipo, texto, filas=[(i, t, '') for i, t in opciones] + [(ID_PERSONA, 'Hablar con alguien', '')])


def menu(config):
    saludo = config.saludo or f'¡Hola! Soy el asistente de {config.empresa.nombre}. ¿En qué te ayudo?'
    return _con_menu(config, 'menu', saludo)


def derivar(config, motivo=''):
    texto = (motivo + ' ' if motivo else '') + 'Te paso con una persona del equipo; en breve te escriben.'
    return _con_menu(config, 'derivado', texto.strip())


def _sistema(config):
    """Instrucciones mínimas + datos de ESTA empresa (contexto corto = menos tokens)."""
    tono = 'formal (usted)' if config.tono == 'formal' else 'cercano (tú)'
    datos = '\n'.join(f'- {r.titulo}: {r.respuesta}' for r in _respuestas(config))
    return (
        f'Eres el asistente de WhatsApp de "{config.empresa.nombre}". Responde en español, tono {tono}, '
        'en un solo mensaje corto. Usa SOLO estos datos; si no está aquí, di que no lo sabes y ofrece '
        f'pasar con una persona. Nunca inventes precios ni stock.\nDatos del negocio:\n{datos}'
    )


def _con_ia(config, texto):
    proveedor = obtener_proveedor()
    inicio = time.monotonic()
    try:
        r = proveedor.generar(_sistema(config), texto)
    except ErrorIA:
        cuota.registrar_consumo(config.empresa, proveedor=proveedor.nombre, modelo='', tokens_entrada=0,
                                tokens_salida=0, duracion_ms=int((time.monotonic() - inicio) * 1000),
                                resultado='error')
        return derivar(config, 'Ahora no puedo responder eso.')
    cuota.registrar_consumo(config.empresa, proveedor=proveedor.nombre, modelo=r.modelo,
                            tokens_entrada=r.tokens_entrada, tokens_salida=r.tokens_salida,
                            duracion_ms=int((time.monotonic() - inicio) * 1000), resultado='ok')
    return Respuesta('ia', r.texto)


def procesar(config, texto=None, id_opcion=None):
    if id_opcion:
        if id_opcion == ID_PERSONA:
            return derivar(config)
        if id_opcion.startswith('r') and id_opcion[1:].isdigit():
            guardada = _respuestas(config).filter(pk=int(id_opcion[1:])).first()
            if guardada:
                return Respuesta('guardada', guardada.respuesta)
        return menu(config)

    limpio = normalizar_texto(texto).strip(' ¡!¿?.,')
    if not limpio or limpio in SALUDOS:
        return menu(config)
    for guardada in _respuestas(config):
        if guardada.coincide(texto):
            return Respuesta('guardada', guardada.respuesta)
    if cuota.puede_usar_ia(config):
        return _con_ia(config, texto)
    return derivar(config, 'No tengo esa respuesta guardada.')


def enviar(adaptador, canal, numero, respuesta):
    if respuesta.botones:
        return adaptador.enviar_botones(canal, numero, respuesta.texto, respuesta.botones)
    if respuesta.filas:
        return adaptador.enviar_lista(canal, numero, respuesta.texto, 'Ver opciones', respuesta.filas)
    return adaptador.enviar_texto(canal, numero, respuesta.texto)
