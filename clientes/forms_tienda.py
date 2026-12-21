"""Formularios del ingreso de clientes de la tienda online (tienda T2/T9). Textos en español.

Tienda T9 (S14): no hay registro libre; las cuentas las crea el personal desde el sistema (clientes.cuentas).
"""
from django import forms

from empresas.models import ZonaEnvio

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


class DireccionEntregaForm(forms.Form):
    """P2 T1 (S2): alta y edición de una dirección guardada. La zona es una de las activas de ESTA tienda."""
    alias = forms.CharField(label='Nombre de la dirección', max_length=60,
                            error_messages={'required': 'Ponle un nombre a la dirección (por ejemplo: Casa).'})
    direccion = forms.CharField(label='Dirección', max_length=250,
                                error_messages={'required': 'Escribe la dirección de entrega.'})
    zona = forms.ModelChoiceField(label='Zona de entrega', queryset=None, required=False,
                                  error_messages={'invalid_choice': 'Elige tu zona de entrega.'})
    referencia = forms.CharField(label='Referencia', max_length=200, required=False)
    predeterminada = forms.BooleanField(label='Usar como mi dirección predeterminada', required=False)

    def __init__(self, *args, empresa, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['zona'].queryset = ZonaEnvio.activas_de(empresa)
        # Con zonas configuradas la entrega a domicilio las necesita; si la tienda no tiene, el campo no se pide.
        self.fields['zona'].required = self.fields['zona'].queryset.exists()
        self.fields['zona'].error_messages['required'] = 'Elige tu zona de entrega.'
