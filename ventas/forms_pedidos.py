"""Formulario del pedido público de la tienda (Sprint 1, T3: S2, S4, S14, S15).

Solo valida la forma de los datos. Las reglas del negocio (dirección del domicilio, efectivo solo con retiro,
fecha y hora de entrega) las aplica `Venta.clean()` desde `pedidos.crear_pedido_tienda`, para no duplicarlas.
"""
import re
import uuid
import warnings
from decimal import Decimal
from io import BytesIO

from django import forms
from django.core.files.base import ContentFile
from PIL import Image, ImageOps

from clientes.validadores import MENSAJE_CEDULA_RUC_INVALIDO, es_identificacion_valida, limpiar_identificacion
from ventas.models import Venta

CEDULA_VALIDA = re.compile(r'^[0-9A-Za-z-]{5,20}$')
METODOS_PUBLICOS = [('transferencia', 'Transferencia'), ('efectivo', 'Efectivo al retirar')]


class PedidoPublicoForm(forms.Form):
    nombre = forms.CharField(
        max_length=200, label='Nombre',
        error_messages={'required': 'Escribe tu nombre.', 'max_length': 'El nombre es demasiado largo.'},
    )
    telefono = forms.CharField(
        max_length=30, label='Teléfono',
        error_messages={'required': 'Escribe tu teléfono.', 'max_length': 'El teléfono es demasiado largo.'},
    )
    cedula = forms.CharField(max_length=20, required=False, label='Cédula (opcional)')
    tipo_entrega = forms.ChoiceField(
        choices=Venta.TIPO_ENTREGA_CHOICES, label='Tipo de entrega',
        error_messages={
            'required': 'Elige retiro o entrega a domicilio.',
            'invalid_choice': 'Elige retiro o entrega a domicilio.',
        },
    )
    direccion_entrega = forms.CharField(max_length=500, required=False, label='Dirección de entrega')
    # Opcional aquí: Venta.clean() la exige para los pedidos ("Elige la fecha y hora de entrega.").
    fecha_hora_entrega = forms.DateTimeField(
        required=False, label='Fecha y hora de entrega',
        error_messages={'invalid': 'La fecha y hora de entrega no es válida.'},
    )
    metodo_pago = forms.ChoiceField(
        choices=METODOS_PUBLICOS, label='Método de pago',
        error_messages={
            'required': 'Elige cómo vas a pagar.',
            'invalid_choice': 'Elige transferencia o efectivo al retirar.',
        },
    )

    def clean_nombre(self):
        return ' '.join(self.cleaned_data['nombre'].split())

    def clean_telefono(self):
        return self.cleaned_data['telefono'].strip()

    def clean_cedula(self):
        cedula = self.cleaned_data.get('cedula', '').strip()
        if cedula and not CEDULA_VALIDA.match(cedula):
            raise forms.ValidationError('La cédula solo puede tener letras y números (de 5 a 20 caracteres).')
        # Compra robusta T2 (S5): solo se valida si la escribió (bajo $50 es opcional); sin espacios ni guiones.
        cedula = limpiar_identificacion(cedula)
        if cedula and not es_identificacion_valida(cedula):
            raise forms.ValidationError(MENSAJE_CEDULA_RUC_INVALIDO)
        return cedula

    def clean_direccion_entrega(self):
        return self.cleaned_data.get('direccion_entrega', '').strip()


# ── Comprobante de pago (T4: S5, S6) ─────────────────────────────────────────────────────────────────
MAX_BYTES_COMPROBANTE = 5 * 1024 * 1024
# Pillow detecta como `MPO` los JPEG de varias imágenes que guardan algunos teléfonos: se aceptan y se guardan
# como JPEG (solo el primer cuadro). Valor: (formato con el que se vuelve a guardar, extensión).
FORMATOS_COMPROBANTE = {
    'JPEG': ('JPEG', '.jpg'),
    'MPO': ('JPEG', '.jpg'),
    'PNG': ('PNG', '.png'),
    'WEBP': ('WEBP', '.webp'),
}
MAX_PIXELES_COMPROBANTE = 25_000_000   # 25 megapíxeles: decodificar más agotaría la memoria del servidor
CALIDAD_JPEG = 90
MENSAJE_IMAGEN_INVALIDA = 'El archivo no es una imagen válida. Sube una foto JPG, PNG o WEBP.'
MENSAJE_IMAGEN_PESADA = 'La imagen pesa más de 5 MB. Sube una más liviana.'
MENSAJE_IMAGEN_GRANDE = 'La imagen es demasiado grande (más de 25 megapíxeles). Sube una foto más pequeña.'

MODOS_PNG = {'1', 'L', 'LA', 'I', 'I;16', 'RGB', 'RGBA'}


def _imagen_limpia(imagen, formato):
    """Copia de los píxeles de `imagen` sin metadatos (texto, EXIF, miniaturas, bytes sobrantes), lista para guardar.

    Se respeta la orientación EXIF antes de descartarla, para que la foto no quede girada.
    """
    copia = ImageOps.exif_transpose(imagen)
    if formato == 'JPEG' and copia.mode not in ('L', 'RGB', 'CMYK'):
        copia = copia.convert('RGB')
    elif formato == 'PNG' and copia.mode not in MODOS_PNG:
        # P y los demás modos se pasan a color real; con transparencia solo si la imagen la tenía.
        tiene_alfa = 'transparency' in copia.info or 'A' in copia.mode or 'a' in copia.mode
        copia = copia.convert('RGBA' if tiene_alfa else 'RGB')
    copia.info = {}
    return copia


def _jpeg_completo(datos):
    """True si el JPEG llega hasta su marcador final (EOI) recorriendo sus segmentos.

    Pillow no avisa cuando a un JPEG le faltan datos (rellena de gris y sigue), y `verify()` no lo revisa.
    Se recorren los segmentos por su longitud, así que una miniatura EXIF con su propio EOI no engaña. En un
    MPO solo cuenta el primer cuadro, que es el único que se guarda.
    """
    total = len(datos)
    if datos[:2] != b'\xff\xd8':
        return False
    i = 2
    while i + 1 < total:
        if datos[i] != 0xFF:
            return False
        marcador = datos[i + 1]
        if marcador == 0xFF:          # byte de relleno antes de un marcador
            i += 1
            continue
        if marcador == 0xD9:          # EOI
            return True
        if marcador == 0x01 or 0xD0 <= marcador <= 0xD7:   # marcadores sin longitud
            i += 2
            continue
        if i + 3 >= total:
            return False
        largo = int.from_bytes(datos[i + 2:i + 4], 'big')
        if largo < 2:
            return False
        i += 2 + largo
        if marcador == 0xDA:          # SOS: sigue la parte comprimida, hasta el próximo marcador de verdad
            while True:
                j = datos.find(b'\xff', i)
                if j < 0 or j + 1 >= total:
                    return False
                siguiente = datos[j + 1]
                if siguiente == 0x00 or 0xD0 <= siguiente <= 0xD7:   # FF 00 (relleno) y RSTn son parte de los datos
                    i = j + 2
                elif siguiente == 0xFF:
                    i = j + 1
                else:
                    i = j
                    break
    return False


def procesar_imagen(archivo):
    """Verifica que `archivo` sea una imagen real y devuelve `(bytes, extensión)` de una copia limpia.

    S6: no se confía en la extensión ni en el content-type del navegador. Con Pillow se (1) abre y comprueba el
    formato y el tamaño en píxeles, (2) verifica la estructura, (3) se vuelve a abrir y se decodifica entera
    (`verify()` no revisa los JPEG) y (4) se re-codifica en el mismo formato. Lo que se guarda es esa copia, no
    los bytes que mandó el cliente, así que no puede llevar HTML agregado al final ni texto en metadatos.
    Cualquier fallo de Pillow cuenta como imagen inválida.
    """
    try:
        archivo.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(archivo) as imagen:
                formato_original = imagen.format
                ancho, alto = imagen.size
                if formato_original not in FORMATOS_COMPROBANTE:
                    raise forms.ValidationError(MENSAJE_IMAGEN_INVALIDA, code='invalid_image')
                if ancho * alto > MAX_PIXELES_COMPROBANTE:
                    raise forms.ValidationError(MENSAJE_IMAGEN_GRANDE, code='too_many_pixels')
                imagen.verify()
            archivo.seek(0)
            if formato_original in ('JPEG', 'MPO') and not _jpeg_completo(archivo.read()):
                raise forms.ValidationError(MENSAJE_IMAGEN_INVALIDA, code='invalid_image')
            archivo.seek(0)
            with Image.open(archivo) as imagen:
                imagen.load()
                formato, extension = FORMATOS_COMPROBANTE[formato_original]
                limpia = _imagen_limpia(imagen, formato)
                salida = BytesIO()
                if formato == 'JPEG':
                    limpia.save(salida, format='JPEG', quality=CALIDAD_JPEG, optimize=True)
                elif formato == 'WEBP':
                    limpia.save(salida, format='WEBP', quality=CALIDAD_JPEG, method=4)
                else:
                    limpia.save(salida, format='PNG')
    except forms.ValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise forms.ValidationError(MENSAJE_IMAGEN_GRANDE, code='too_many_pixels')
    except Exception:
        raise forms.ValidationError(MENSAJE_IMAGEN_INVALIDA, code='invalid_image')
    finally:
        archivo.seek(0)
    return salida.getvalue(), extension


class ComprobanteForm(forms.Form):
    imagen = forms.FileField(
        label='Foto del comprobante', allow_empty_file=False,
        error_messages={
            'required': 'Sube la foto de tu comprobante.',
            'missing': 'Sube la foto de tu comprobante.',
            'empty': MENSAJE_IMAGEN_INVALIDA,
            'invalid': MENSAJE_IMAGEN_INVALIDA,
        },
    )
    monto_declarado = forms.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0.01'), label='Monto transferido',
        error_messages={
            'required': 'Escribe el monto que transferiste.',
            'invalid': 'Escribe el monto como un número, por ejemplo 11.50.',
            'min_value': 'Escribe un monto mayor a cero.',
            'max_digits': 'El monto es demasiado grande.',
            'max_whole_digits': 'El monto es demasiado grande.',
            'max_decimal_places': 'El monto solo puede tener dos decimales.',
        },
    )

    def clean_imagen(self):
        imagen = self.cleaned_data['imagen']
        if imagen.size > MAX_BYTES_COMPROBANTE:
            raise forms.ValidationError(MENSAJE_IMAGEN_PESADA, code='too_big')
        contenido, extension = procesar_imagen(imagen)
        # Se guarda la copia limpia, con nombre aleatorio y la extensión del formato verificado: ni el nombre
        # ni los bytes del cliente llegan al almacenamiento.
        return ContentFile(contenido, name=f'{uuid.uuid4().hex}{extension}')

    def mensajes(self):
        """Todos los errores en una lista plana de textos (para mostrarlos juntos en la página)."""
        return [mensaje for lista in self.errors.values() for mensaje in lista]
