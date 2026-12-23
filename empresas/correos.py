"""Correos transaccionales (Referidos R0a, S10): plantilla del superadmin + datos que entrega cada módulo.

Reglas:
- Las variables van entre llaves ({nombre}); una variable desconocida queda tal cual, nunca rompe.
- Los valores se escapan en el HTML: un nombre con «<script>» se muestra como texto.
- El diseño es fijo y sin imágenes; el botón solo acepta direcciones http(s).
- `enviar_transaccional` nunca lanza: un fallo del correo no rompe el registro, la compra ni el canje.
"""
import logging
import re
from html import escape

from .mail_utils import enviar_correo_saas

logger = logging.getLogger(__name__)

PLANTILLAS_POR_DEFECTO = {
    'verificacion_correo': {
        'asunto': 'Tu código de verificación: {codigo}',
        'cuerpo': 'Hola {nombre}:\n\nTu código para verificar tu correo en {tienda} es {codigo}.\n'
                  'Vence en 30 minutos. Si no lo pediste, ignora este mensaje.',
        'texto_boton': '',
    },
    'premio_ganado': {
        'asunto': '¡{nombre}, ganaste un premio en {tienda}!',
        'cuerpo': 'Hola {nombre}:\n\nGanaste {premio}. Puedes canjearlo {formas_canje}.\nVence el {vence}.',
        'texto_boton': 'Ver mi premio',
    },
    'recordatorio_premio': {
        'asunto': 'Tu premio en {tienda} te espera',
        'cuerpo': 'Hola {nombre}:\n\nTodavía no canjeaste {premio}. Puedes canjearlo {formas_canje}.\n'
                  'Vence el {vence}.',
        'texto_boton': 'Canjear mi premio',
    },
}
_VARIABLE = re.compile(r'\{([a-z_]+)\}')


def _reemplazar(texto, contexto, escapar):
    def valor(m):
        if m.group(1) not in contexto:
            return escape(m.group(0)) if escapar else m.group(0)
        v = str(contexto[m.group(1)])
        return escape(v) if escapar else v
    if not escapar:
        return _VARIABLE.sub(valor, texto)
    # En HTML se escapa también el texto fijo de la plantilla, no solo las variables.
    partes, ultimo = [], 0
    for m in _VARIABLE.finditer(texto):
        partes.append(escape(texto[ultimo:m.start()]))
        partes.append(valor(m))
        ultimo = m.end()
    partes.append(escape(texto[ultimo:]))
    return ''.join(partes)


def renderizar(clave, contexto):
    """(asunto, texto plano, html) del correo `clave` con los datos de `contexto`."""
    from .models import PlantillaCorreo
    guardada = PlantillaCorreo.objects.filter(clave=clave).first()
    base = PLANTILLAS_POR_DEFECTO[clave]
    asunto_t = guardada.asunto if guardada else base['asunto']
    cuerpo_t = guardada.cuerpo if guardada else base['cuerpo']
    texto_boton = guardada.texto_boton if guardada else base['texto_boton']
    color = guardada.color if guardada else '#4F46E5'

    asunto = _reemplazar(asunto_t, contexto, escapar=False).replace('\n', ' ')[:150]
    texto = _reemplazar(cuerpo_t, contexto, escapar=False)
    cuerpo_html = _reemplazar(cuerpo_t, contexto, escapar=True).replace('\n', '<br>')
    url = str(contexto.get('boton_url') or '')
    boton = ''
    if texto_boton and re.match(r'^https?://', url):
        texto += f'\n\n{texto_boton}: {url}'
        boton = (f'<p style="margin:24px 0"><a href="{escape(url)}" style="background:{escape(color)};color:#fff;'
                 f'padding:12px 20px;border-radius:8px;text-decoration:none;font-weight:bold">'
                 f'{escape(texto_boton)}</a></p>')
    html = ('<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto;color:#1f2937;'
            f'font-size:15px;line-height:1.5">{cuerpo_html}{boton}</div>')
    return asunto, texto, html


def enviar_transaccional(clave, destinatario, contexto):
    """Envía el correo `clave`. Devuelve True si salió; False si no (sin lanzar nunca)."""
    if not destinatario:
        return False
    try:
        asunto, texto, html = renderizar(clave, contexto)
        return bool(enviar_correo_saas(asunto, texto, [destinatario], html_message=html))
    except Exception:  # noqa: BLE001 - SMTP, límite diario, plantilla: el flujo que lo pidió sigue
        logger.exception('No se pudo enviar el correo transaccional %s.', clave)
        return False
