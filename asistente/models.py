import re

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from empresas.fields import EncryptedTextField

MENSAJE_NUMERO = (
    'Ingresa el número de WhatsApp en formato internacional, solo dígitos '
    '(por ejemplo +593 99 123 4567): entre 8 y 15 dígitos.'
)


def normalizar_numero(valor):
    """Deja solo los dígitos de un número de WhatsApp ('+593 99 123 4567' -> '593991234567')."""
    return re.sub(r'\D', '', valor or '')


def validar_numero_dueno(valor):
    """Acepta dígitos con separadores comunes (+, espacios, guiones, puntos, paréntesis)."""
    valor = (valor or '').strip()
    if not re.fullmatch(r'\+?[\d\s().-]+', valor) or not 8 <= len(normalizar_numero(valor)) <= 15:
        raise ValidationError(MENSAJE_NUMERO, code='numero_invalido')


class CanalWhatsApp(models.Model):
    """Canal de WhatsApp Cloud API de un negocio (uno por empresa).

    Lo da de alta el superadmin a mano, junto al dueño (S7). El token se guarda cifrado
    (RS-03) y no debe salir en __str__, registros ni mensajes de error.
    """
    empresa = models.OneToOneField(
        'empresas.Empresa', on_delete=models.CASCADE, related_name='canal_whatsapp',
        verbose_name='Empresa',
    )
    phone_number_id = models.CharField(
        'ID del número de teléfono (Meta)', max_length=40,
        validators=[RegexValidator(r'^\d+$', 'El ID del número de teléfono solo lleva dígitos.')],
    )
    token = EncryptedTextField('Token de acceso')
    numero_dueno = models.CharField(
        'Número de WhatsApp del dueño', max_length=25, validators=[validar_numero_dueno],
        help_text='Formato internacional, por ejemplo +593 99 123 4567. Se guarda solo con dígitos.',
    )
    activo = models.BooleanField('Activo', default=True)
    creado_en = models.DateTimeField('Creado', auto_now_add=True)
    actualizado_en = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        verbose_name = 'canal de WhatsApp'
        verbose_name_plural = 'canales de WhatsApp'

    def __str__(self):
        # Nunca incluir el token.
        return f'Canal de WhatsApp de {self.empresa}'

    def clean(self):
        super().clean()
        self.numero_dueno = normalizar_numero(self.numero_dueno)

    def save(self, *args, **kwargs):
        self.numero_dueno = normalizar_numero(self.numero_dueno)
        super().save(*args, **kwargs)

    @property
    def tiene_token(self):
        return bool(self.token)

    @classmethod
    def de_empresa(cls, empresa):
        """Canal activo de ESTA empresa, o None (sin canal, inactivo o empresa vacía)."""
        if empresa is None:
            return None
        return cls.objects.filter(empresa=empresa, activo=True).select_related('empresa').first()
