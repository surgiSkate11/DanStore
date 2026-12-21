"""Formulario de la página de invitación (R1b, S5, S12). Solo valida la FORMA; que la persona ya sea cliente de la
tienda, el auto-referido y el antifraude los decide `referidos.servicio` (necesitan la empresa y al referidor).
Los textos de error están en español y cualquier basura termina en un error del campo, nunca en un 500.
"""
import re

from django import forms

from clientes.models import normalizar_cedula
from ventas.models import es_consumidor_final, solo_nueves

from .servicio import normalizar_telefono

OBLIGATORIO = 'Este dato es obligatorio.'


class InvitacionForm(forms.Form):
    nombre = forms.CharField(label='Nombre completo', max_length=120, strip=True,
                             error_messages={'required': OBLIGATORIO,
                                             'max_length': 'El nombre no puede pasar de 120 caracteres.'})
    cedula = forms.CharField(label='Cédula', max_length=30, strip=True,
                             error_messages={'required': OBLIGATORIO, 'max_length': 'La cédula no es válida.'})
    email = forms.EmailField(label='Correo electrónico', max_length=254,
                             error_messages={'required': OBLIGATORIO, 'invalid': 'Ingresa un correo válido.',
                                             'max_length': 'Ingresa un correo válido.'})
    telefono = forms.CharField(label='Teléfono', max_length=30, strip=True,
                               error_messages={'required': OBLIGATORIO, 'max_length': 'El teléfono no es válido.'})
    password = forms.CharField(label='Crea tu contraseña', widget=forms.PasswordInput, max_length=128,
                               error_messages={'required': OBLIGATORIO})
    password2 = forms.CharField(label='Repite la contraseña', widget=forms.PasswordInput, max_length=128,
                                error_messages={'required': OBLIGATORIO})

    def clean_nombre(self):
        nombre = re.sub(r'\s+', ' ', self.cleaned_data['nombre']).strip()
        if len(nombre) < 2:
            raise forms.ValidationError('Escribe tu nombre completo.')
        return nombre

    def clean_cedula(self):
        cedula = normalizar_cedula(self.cleaned_data['cedula'])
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
            raise forms.ValidationError('La contraseña debe tener al menos 8 caracteres.')
        return clave

    def clean(self):
        datos = super().clean()
        if datos.get('password') and datos.get('password2') and datos['password'] != datos['password2']:
            self.add_error('password2', 'Las contraseñas no coinciden.')
        return datos
