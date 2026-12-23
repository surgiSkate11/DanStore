"""Formulario de la página de invitación (R1b, S5, S12). Solo valida la FORMA; que la persona ya sea cliente de la
tienda, el auto-referido y el antifraude los decide `referidos.servicio` (necesitan la empresa y al referidor).
Los textos de error están en español y cualquier basura termina en un error del campo, nunca en un 500.
"""
from django import forms

from clientes.forms_tienda import DatosDeCuentaForm

OBLIGATORIO = 'Este dato es obligatorio.'


class InvitacionForm(DatosDeCuentaForm):
    """Registro por invitación: los mismos datos que el registro libre, pero con la cédula obligatoria."""
    cedula = forms.CharField(label='Cédula', max_length=30, strip=True,
                             error_messages={'required': OBLIGATORIO, 'max_length': 'La cédula no es válida.'})
