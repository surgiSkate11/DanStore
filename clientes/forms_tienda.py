"""Formularios del ingreso de clientes de la tienda online (tienda T2/T9). Textos en español.

Tienda T9 (S14): las cuentas las crea el personal desde el sistema (clientes.cuentas); desde la Tienda T3 también
se pueden crear solas con el registro (DatosDeCuentaForm) verificando el correo.
"""
import re

from django import forms

from .models import normalizar_cedula, normalizar_telefono

MENSAJE_CLAVE_CORTA = 'La contraseña debe tener al menos 8 caracteres.'
MENSAJE_OBLIGATORIO = 'Este dato es obligatorio.'


class IngresoClienteForm(forms.Form):
    usuario = forms.CharField(label='Cédula o correo', max_length=254,
                              error_messages={'required': MENSAJE_OBLIGATORIO})
    password = forms.CharField(label='Contraseña', widget=forms.PasswordInput,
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


MENSAJE_TERMINOS = 'Debes aceptar los términos y la política de privacidad para crear tu cuenta.'


class DatosDeCuentaForm(forms.Form):
    """Datos del registro propio (T3) y de la invitación (R1b): una sola validación para los dos caminos.

    Solo valida la FORMA; que la persona ya tenga cuenta lo decide `clientes.registro`. La cédula es opcional aquí
    (la invitación la vuelve obligatoria). Las casillas de consentimiento nunca vienen marcadas (T4b).
    """
    nombre = forms.CharField(label='Nombre completo', max_length=120, strip=True,
                             error_messages={'required': MENSAJE_OBLIGATORIO,
                                             'max_length': 'El nombre no puede pasar de 120 caracteres.'})
    telefono = forms.CharField(label='Teléfono', max_length=30, strip=True,
                               error_messages={'required': MENSAJE_OBLIGATORIO, 'max_length': 'El teléfono no es válido.'})
    email = forms.EmailField(label='Correo electrónico', max_length=254,
                             error_messages={'required': MENSAJE_OBLIGATORIO, 'invalid': 'Ingresa un correo válido.',
                                             'max_length': 'Ingresa un correo válido.'})
    cedula = forms.CharField(label='Cédula (opcional)', max_length=30, strip=True, required=False,
                             error_messages={'max_length': 'La cédula no es válida.'})
    password = forms.CharField(label='Crea tu contraseña', widget=forms.PasswordInput, max_length=128,
                               error_messages={'required': MENSAJE_OBLIGATORIO})
    password2 = forms.CharField(label='Repite la contraseña', widget=forms.PasswordInput, max_length=128,
                                error_messages={'required': MENSAJE_OBLIGATORIO})
    acepta_terminos = forms.BooleanField(required=True, error_messages={'required': MENSAJE_TERMINOS})
    acepta_promociones = forms.BooleanField(required=False)

    def clean_nombre(self):
        nombre = re.sub(r'\s+', ' ', self.cleaned_data['nombre']).strip()
        if len(nombre) < 2:
            raise forms.ValidationError('Escribe tu nombre completo.')
        return nombre

    def clean_cedula(self):
        from ventas.models import es_consumidor_final, solo_nueves
        original = self.cleaned_data.get('cedula') or ''
        if not original.strip() and not self.fields['cedula'].required:
            return ''
        cedula = normalizar_cedula(original)
        if not 5 <= len(cedula) <= 20 or es_consumidor_final(cedula) or solo_nueves(cedula):
            raise forms.ValidationError('Ingresa una cédula válida.')
        return cedula

    def clean_telefono(self):
        telefono = normalizar_telefono(self.cleaned_data['telefono'])
        if not 7 <= len(telefono.lstrip('+')) <= 15:
            raise forms.ValidationError('El teléfono debe tener entre 7 y 15 dígitos.')
        return telefono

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


class RegistroTiendaForm(DatosDeCuentaForm):
    """Registro libre en la tienda (T3): nombre, teléfono, correo, cédula opcional y contraseña."""


class CorregirDatosForm(DatosDeCuentaForm):
    """«Mi cuenta»: corregir nombre y teléfono con las mismas reglas del registro. El correo tiene su propio código."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in ('email', 'cedula', 'password', 'password2', 'acepta_terminos', 'acepta_promociones'):
            del self.fields[campo]
