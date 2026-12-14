"""Validación única de archivos subidos (diagnóstico 9.3).

El tipo se decide por el contenido real del archivo, nunca por el nombre ni
por el Content-Type que manda el navegador. Las imágenes se abren y se
verifican con Pillow, con tope de bytes y de píxeles, y la extensión final
sale del formato detectado.
"""
import os
import warnings

from django.core.exceptions import ValidationError
from PIL import Image

MAX_BYTES_IMAGEN = 5 * 1024 * 1024
MAX_BYTES_DOCUMENTO = 10 * 1024 * 1024
MAX_PIXELES_IMAGEN = 25_000_000

# Formato que informa Pillow -> extensión que se guarda.
FORMATOS_IMAGEN = {
    'JPEG': 'jpg',
    'MPO': 'jpg',
    'PNG': 'png',
    'WEBP': 'webp',
    'GIF': 'gif',
}

# Firmas de los primeros bytes de los otros formatos aceptados.
FIRMAS = {
    'pdf': (b'%PDF-',),
    'ttf': (b'\x00\x01\x00\x00', b'true'),
    'otf': (b'OTTO',),
}

MENSAJE_IMAGEN_INVALIDA = 'El archivo no es una imagen válida.'
MENSAJE_IMAGEN_GRANDE = 'La imagen es demasiado grande (máximo 25 megapíxeles).'


def _mb(max_bytes):
    return f'{max_bytes // (1024 * 1024)} MB'


def _validar_tamano(archivo, max_bytes):
    if archivo.size > max_bytes:
        raise ValidationError(f'El archivo pesa más de {_mb(max_bytes)}.', code='too_big')


def _formato_imagen(archivo):
    """Formato real de la imagen según Pillow, o ValidationError."""
    try:
        archivo.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(archivo) as imagen:
                formato = imagen.format
                ancho, alto = imagen.size
                if ancho * alto > MAX_PIXELES_IMAGEN:
                    raise ValidationError(MENSAJE_IMAGEN_GRANDE, code='too_many_pixels')
                imagen.verify()
    except ValidationError:
        raise
    except Exception:
        raise ValidationError(MENSAJE_IMAGEN_INVALIDA, code='invalid_image')
    finally:
        archivo.seek(0)
    return formato


def validar_imagen(archivo, permitidas=None, max_bytes=MAX_BYTES_IMAGEN):
    """Valida una imagen subida y devuelve su extensión real ('jpg', 'png'...).

    `permitidas` limita las extensiones aceptadas; por defecto, todas las de
    FORMATOS_IMAGEN.
    """
    _validar_tamano(archivo, max_bytes)
    permitidas = set(permitidas or FORMATOS_IMAGEN.values())
    extension = FORMATOS_IMAGEN.get(_formato_imagen(archivo))
    if extension not in permitidas:
        raise ValidationError(MENSAJE_IMAGEN_INVALIDA, code='invalid_image')
    return extension


def renombrar_con_extension(archivo, extension):
    """Deja el nombre del archivo con la extensión del formato real."""
    base = os.path.splitext(os.path.basename(archivo.name or ''))[0] or 'archivo'
    archivo.name = f'{base}.{extension}'
    return archivo


def validar_archivo(archivo, permitidas, max_bytes_imagen=MAX_BYTES_IMAGEN,
                    max_bytes_documento=MAX_BYTES_DOCUMENTO):
    """Valida un archivo que puede ser imagen, PDF o fuente y devuelve su
    extensión real. Lanza ValidationError si el contenido no coincide con
    ninguna de las extensiones permitidas."""
    permitidas = {'jpg' if ext == 'jpeg' else ext for ext in permitidas}
    lista = ', '.join(sorted(ext.upper() for ext in permitidas))
    mensaje = f'Solo se permiten archivos {lista}.'

    archivo.seek(0)
    cabecera = archivo.read(8)
    archivo.seek(0)
    for extension, firmas in FIRMAS.items():
        if extension in permitidas and cabecera.startswith(firmas):
            _validar_tamano(archivo, max_bytes_documento)
            return extension

    imagenes = permitidas & set(FORMATOS_IMAGEN.values())
    if not imagenes:
        raise ValidationError(mensaje, code='invalid_type')
    try:
        return validar_imagen(archivo, imagenes, max_bytes_imagen)
    except ValidationError as error:
        if error.code == 'invalid_image':
            raise ValidationError(mensaje, code='invalid_type')
        raise


EXTENSIONES_ADJUNTO_TICKET = ('jpg', 'png', 'webp', 'pdf')


def validar_adjunto_ticket(archivo):
    """Valida el adjunto de un mensaje de soporte (imagen JPG/PNG/WEBP o PDF),
    le deja la extensión real y devuelve el archivo listo para guardar."""
    extension = validar_archivo(archivo, EXTENSIONES_ADJUNTO_TICKET)
    return renombrar_con_extension(archivo, extension)
