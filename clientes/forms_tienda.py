"""Formularios del ingreso de clientes de la tienda online (tienda T2/T9). Textos en español.

Tienda T9 (S14): no hay registro libre; las cuentas las crea el personal desde el sistema (clientes.cuentas).
"""
from django import forms

MENSAJE_CLAVE_CORTA = 'La contraseña debe tener al menos 8 caracteres.'
MENSAJE_OBLIGATORIO = 'Este dato es obligatorio.'


class IngresoClienteForm(forms.Form):
    usuario = forms.CharField(label='Cédula o correo', max_length=254,
                              error_messages={'required': MENSAJE_OBLIGATORIO})
    password = forms.CharField(label='Contraseña o clave temporal', widget=forms.PasswordInput,
                               error_messages={'required': MENSAJE_OBLIGATORIO})


class CrearContrasenaForm(forms.Form):
    """Primer acceso (o recuperación): el cliente ya validó su clave temporal y elige su propia contraseña."""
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
