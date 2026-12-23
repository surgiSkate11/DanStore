"""Formularios de la cuenta del comprador (F6). Textos en español. Sin cédula: el perfil global no la guarda."""
import re

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from . import ubicacion

MENSAJE_OBLIGATORIO = 'Este dato es obligatorio.'
MENSAJE_TERMINOS = 'Debes aceptar los términos y la política de privacidad para crear tu cuenta.'
MENSAJE_CORREO = 'Ingresa un correo válido.'


def _nombre_limpio(valor):
    nombre = re.sub(r'\s+', ' ', valor or '').strip()
    if len(nombre) < 2:
        raise forms.ValidationError('Escribe tu nombre completo.')
    return nombre


class RegistroCompradorForm(forms.Form):
    """Registro propio. La casilla de términos es obligatoria y nunca viene marcada."""
    nombre = forms.CharField(label='Nombre completo', max_length=120, strip=True,
                             error_messages={'required': MENSAJE_OBLIGATORIO,
                                             'max_length': 'El nombre no puede pasar de 120 caracteres.'})
    email = forms.EmailField(label='Correo electrónico', max_length=254,
                             error_messages={'required': MENSAJE_OBLIGATORIO, 'invalid': MENSAJE_CORREO,
                                             'max_length': MENSAJE_CORREO})
    telefono = forms.CharField(label='Teléfono (opcional)', max_length=30, strip=True, required=False,
                               error_messages={'max_length': 'El teléfono no es válido.'})
    password = forms.CharField(label='Crea tu contraseña', widget=forms.PasswordInput, max_length=128, strip=False,
                               error_messages={'required': MENSAJE_OBLIGATORIO})
    password2 = forms.CharField(label='Repite la contraseña', widget=forms.PasswordInput, max_length=128, strip=False,
                                error_messages={'required': MENSAJE_OBLIGATORIO})
    acepta_terminos = forms.BooleanField(required=True, error_messages={'required': MENSAJE_TERMINOS})

    def clean_nombre(self):
        return _nombre_limpio(self.cleaned_data.get('nombre'))

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        # Solo ASCII: el correo se guarda en minúsculas y la base lo exige; mayúsculas raras no deben romper la unicidad.
        if not email.isascii():
            raise forms.ValidationError(MENSAJE_CORREO)
        return email

    def clean_password(self):
        clave = self.cleaned_data['password']
        try:
            validate_password(clave)
        except ValidationError as error:
            raise forms.ValidationError(list(error.messages)) from None
        return clave

    def clean(self):
        datos = super().clean()
        if datos.get('password') and datos.get('password2') and datos['password'] != datos['password2']:
            self.add_error('password2', 'Las contraseñas no coinciden.')
        return datos


class IngresoCompradorForm(forms.Form):
    """Ingreso: errores de forma sin pistas; el mensaje de credenciales lo pone la vista."""
    email = forms.CharField(label='Correo electrónico', max_length=254, strip=True)
    password = forms.CharField(label='Contraseña', widget=forms.PasswordInput, max_length=128, strip=False)


class PerfilCompradorForm(forms.Form):
    """Perfil mínimo: nombre y teléfono. El correo no se edita aquí (cambiarlo exigiría verificarlo de nuevo)."""
    nombre = forms.CharField(label='Nombre', max_length=120, strip=True,
                             error_messages={'required': MENSAJE_OBLIGATORIO,
                                             'max_length': 'El nombre no puede pasar de 120 caracteres.'})
    telefono = forms.CharField(label='Teléfono', max_length=30, strip=True, required=False,
                               error_messages={'max_length': 'El teléfono no es válido.'})

    def clean_nombre(self):
        return _nombre_limpio(self.cleaned_data.get('nombre'))


class EnlazarNegocioForm(forms.Form):
    """Credenciales del negocio para vincular una cuenta que ya existía. Todo opcional: los fallos dan un solo mensaje."""
    usuario = forms.CharField(max_length=254, strip=True, required=False)
    password = forms.CharField(max_length=128, required=False, widget=forms.PasswordInput, strip=False)
    acepto_enlace = forms.BooleanField(required=False)


class UbicacionNegocioForm(forms.Form):
    """Ubicación del local (F5). Solo latitud y longitud; ambas vacías quitan la ubicación.

    Las dos entradas son texto: `ubicacion.leer` es la única regla de rango y de formato (coma o punto decimal).
    """
    latitud = forms.CharField(label='Latitud', required=False, strip=True)
    longitud = forms.CharField(label='Longitud', required=False, strip=True)

    def clean(self):
        from . import ubicacion  # evita el ciclo forms -> ubicacion -> activacion -> models al cargar la app
        datos = super().clean()
        valores = {}
        for campo, limite in (('latitud', ubicacion.LATITUD_MAX), ('longitud', ubicacion.LONGITUD_MAX)):
            try:
                valores[campo] = ubicacion.leer(datos.get(campo), limite, campo)
            except ValidationError as error:
                self.add_error(campo, error)
        if len(valores) == 2:
            if (valores['latitud'] is None) != (valores['longitud'] is None):
                raise ValidationError(ubicacion.MENSAJE_PAR)
            datos.update(valores)
        return datos
