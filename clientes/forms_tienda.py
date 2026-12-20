"""Formularios del ingreso de clientes de la tienda online (tienda T2, S3). Textos en español."""
from django import forms

from .models import CuentaCliente

MENSAJE_CORREO_DUPLICADO = 'Ya existe una cuenta con este correo en esta tienda.'
MENSAJE_CLAVE_CORTA = 'La contraseña debe tener al menos 8 caracteres.'
MENSAJE_OBLIGATORIO = 'Este dato es obligatorio.'
MENSAJE_CEDULA_DUPLICADA = 'Ya existe una cuenta con esta cédula en esta tienda.'
MENSAJE_CUENTA_DE_CAJA = ('Ya tienes una cuenta creada en el local: actívala con el código de tu factura '
                          'o pide uno nuevo en caja.')


class RegistroClienteForm(forms.Form):
    nombre = forms.CharField(label='Nombre', max_length=120, error_messages={'required': MENSAJE_OBLIGATORIO})
    telefono = forms.CharField(label='Teléfono', max_length=25, error_messages={'required': MENSAJE_OBLIGATORIO})
    # Tienda T8: la cédula une el registro de la tienda con las cuentas que crea el cajero (sin duplicados).
    cedula = forms.CharField(label='Cédula', max_length=20, error_messages={'required': MENSAJE_OBLIGATORIO})
    email = forms.EmailField(label='Correo', error_messages={'required': MENSAJE_OBLIGATORIO,
                                                             'invalid': 'Ingresa un correo válido.'})
    password = forms.CharField(label='Contraseña', widget=forms.PasswordInput,
                               error_messages={'required': MENSAJE_OBLIGATORIO})

    def __init__(self, empresa, *args, **kwargs):
        self.empresa = empresa
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if CuentaCliente.objects.filter(empresa=self.empresa, email__iexact=email).exists():
            raise forms.ValidationError(MENSAJE_CORREO_DUPLICADO)
        return email

    def clean_cedula(self):
        cedula = validar_cedula(self.cleaned_data['cedula'])
        existente = CuentaCliente.objects.filter(empresa=self.empresa, cedula=cedula).first()
        if existente is not None:
            raise forms.ValidationError(MENSAJE_CUENTA_DE_CAJA if not existente.tiene_contrasena
                                        else MENSAJE_CEDULA_DUPLICADA)
        return cedula

    def clean_password(self):
        clave = self.cleaned_data['password']
        if len(clave) < 8:
            raise forms.ValidationError(MENSAJE_CLAVE_CORTA)
        return clave


class IngresoClienteForm(forms.Form):
    usuario = forms.CharField(label='Cédula o correo', max_length=254,
                              error_messages={'required': MENSAJE_OBLIGATORIO})
    password = forms.CharField(label='Contraseña', widget=forms.PasswordInput,
                               error_messages={'required': MENSAJE_OBLIGATORIO})


class ActivacionForm(forms.Form):
    """Tienda T8: el cliente activa la cuenta que creó el cajero y elige su propia contraseña."""
    cedula = forms.CharField(label='Cédula', max_length=20, error_messages={'required': MENSAJE_OBLIGATORIO})
    codigo = forms.CharField(label='Código de activación (está en tu factura)', max_length=12,
                             error_messages={'required': MENSAJE_OBLIGATORIO})
    password = forms.CharField(label='Crea tu contraseña', widget=forms.PasswordInput,
                               error_messages={'required': MENSAJE_OBLIGATORIO})
    password2 = forms.CharField(label='Repite la contraseña', widget=forms.PasswordInput,
                                error_messages={'required': MENSAJE_OBLIGATORIO})

    def clean_password(self):
        clave = self.cleaned_data['password']
        if len(clave) < 8:
            raise forms.ValidationError(MENSAJE_CLAVE_CORTA)
        return clave

    def clean(self):
        datos = super().clean()
        if datos.get('password') and datos.get('password2') and datos['password'] != datos['password2']:
            self.add_error('password2', 'Las contraseñas no coinciden.')
        return datos


def validar_cedula(valor):
    """Cédula, RUC o pasaporte (como en el pedido); nunca los nueves del consumidor final."""
    from ventas.forms_pedidos import CEDULA_VALIDA
    from ventas.models import solo_nueves
    cedula = (valor or '').strip()
    if not CEDULA_VALIDA.match(cedula) or not any(c.isdigit() for c in cedula) or solo_nueves(cedula):
        raise forms.ValidationError('Escribe tu número de cédula, RUC o pasaporte.')
    return cedula
