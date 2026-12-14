"""Formularios del ingreso de clientes de la tienda online (tienda T2, S3). Textos en español."""
from django import forms

from .models import CuentaCliente

MENSAJE_CORREO_DUPLICADO = 'Ya existe una cuenta con este correo en esta tienda.'
MENSAJE_CLAVE_CORTA = 'La contraseña debe tener al menos 8 caracteres.'
MENSAJE_OBLIGATORIO = 'Este dato es obligatorio.'


class RegistroClienteForm(forms.Form):
    nombre = forms.CharField(label='Nombre', max_length=120, error_messages={'required': MENSAJE_OBLIGATORIO})
    telefono = forms.CharField(label='Teléfono', max_length=25, error_messages={'required': MENSAJE_OBLIGATORIO})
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

    def clean_password(self):
        clave = self.cleaned_data['password']
        if len(clave) < 8:
            raise forms.ValidationError(MENSAJE_CLAVE_CORTA)
        return clave


class IngresoClienteForm(forms.Form):
    email = forms.EmailField(label='Correo', error_messages={'required': MENSAJE_OBLIGATORIO,
                                                             'invalid': 'Ingresa un correo válido.'})
    password = forms.CharField(label='Contraseña', widget=forms.PasswordInput,
                               error_messages={'required': MENSAJE_OBLIGATORIO})
