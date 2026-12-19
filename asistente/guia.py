"""Configuración guiada del asistente (Fase 2): preguntas con opciones comunes.

`aplicar_guia` guarda la configuración y crea las respuestas base, pero NUNCA enciende el
asistente: el interruptor `habilitado` lo maneja el dueño o el superadmin por separado.
Es idempotente: si el dueño ya editó una respuesta, no se pisa.
"""
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import ConfigAsistente, RespuestaGuardada, validar_numero_dueno

ENTREGAS = {'retiro': 'retiro en el local', 'domicilio': 'envío a domicilio', 'acordar': 'entrega a convenir'}
PAGOS = {'transferencia': 'transferencia bancaria', 'efectivo': 'efectivo', 'tarjeta': 'tarjeta'}

PREGUNTAS = [
    {'clave': 'modo', 'tipo': 'opcion', 'texto': '¿Qué puede hacer el asistente?',
     'opciones': dict(ConfigAsistente.MODO_CHOICES)},
    {'clave': 'tono', 'tipo': 'opcion', 'texto': '¿Cómo saluda?', 'opciones': dict(ConfigAsistente.TONO_CHOICES)},
    {'clave': 'horario', 'tipo': 'texto', 'texto': '¿En qué horario atienden?'},
    {'clave': 'entregas', 'tipo': 'varias', 'texto': '¿Cómo entregan?', 'opciones': ENTREGAS},
    {'clave': 'pagos', 'tipo': 'varias', 'texto': '¿Qué formas de pago aceptan?', 'opciones': PAGOS},
    {'clave': 'derivar_a', 'tipo': 'texto', 'texto': '¿A qué WhatsApp pasamos al cliente si pide una persona?'},
]


def _lista(valores):
    valores = list(valores)
    if len(valores) <= 1:
        return ''.join(valores)
    return ', '.join(valores[:-1]) + ' y ' + valores[-1]


def _validar(respuestas):
    errores = {}
    for pregunta in PREGUNTAS:
        clave, valor = pregunta['clave'], respuestas.get(pregunta['clave'])
        if pregunta['tipo'] == 'opcion' and valor not in pregunta['opciones']:
            errores[clave] = 'Elige una de las opciones.'
        elif pregunta['tipo'] == 'varias' and (
                not valor or not isinstance(valor, (list, tuple)) or not set(valor) <= set(pregunta['opciones'])):
            errores[clave] = 'Elige al menos una de las opciones.'
        elif pregunta['tipo'] == 'texto' and not str(valor or '').strip():
            errores[clave] = 'Este dato es obligatorio.'
    if 'derivar_a' not in errores:
        try:
            validar_numero_dueno(respuestas['derivar_a'])
        except ValidationError as error:
            errores['derivar_a'] = error.messages[0]
    if errores:
        raise ValidationError(errores)


def respuestas_base(respuestas):
    """(título, palabras clave, texto) de las preguntas frecuentes, armadas con lo que contestó el dueño."""
    return [
        ('Horario', 'horario, abren, cierran, atencion, hora',
         f'Atendemos {respuestas["horario"].strip()}.'),
        ('Entregas', 'entrega, envio, domicilio, retiro, delivery',
         f'Hacemos {_lista(ENTREGAS[e] for e in respuestas["entregas"])}.'),
        ('Formas de pago', 'pago, pagar, transferencia, efectivo, tarjeta',
         f'Aceptamos {_lista(PAGOS[p] for p in respuestas["pagos"])}.'),
        ('Hablar con alguien', 'persona, humano, asesor, ayuda',
         'Te paso con una persona del equipo. En breve te escriben.'),
    ]


@transaction.atomic
def aplicar_guia(empresa, respuestas):
    _validar(respuestas)
    config, _ = ConfigAsistente.objects.select_for_update().get_or_create(empresa=empresa)
    config.modo = respuestas['modo']
    config.tono = respuestas['tono']
    config.numero_derivacion = respuestas['derivar_a']
    config.save()  # `habilitado` no se toca
    for orden, (titulo, claves, texto) in enumerate(respuestas_base(respuestas)):
        RespuestaGuardada.objects.get_or_create(
            empresa=empresa, titulo=titulo,
            defaults={'palabras_clave': claves, 'respuesta': texto, 'orden': orden, 'en_menu': True},
        )
    return config
