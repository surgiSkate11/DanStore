from django import forms

from .models import ESTRELLAS_MAX, ESTRELLAS_MIN, MAX_COMENTARIO
from .servicio import MENSAJE_ESTRELLAS

MENSAJE_COMENTARIO_LARGO = f'El comentario no puede pasar de {MAX_COMENTARIO} caracteres.'


class ResenaForm(forms.Form):
    """Lo que envía el cliente: estrellas de 1 a 5 y un comentario opcional."""
    estrellas = forms.IntegerField(
        min_value=ESTRELLAS_MIN, max_value=ESTRELLAS_MAX,
        error_messages={'required': MENSAJE_ESTRELLAS, 'invalid': MENSAJE_ESTRELLAS,
                        'min_value': MENSAJE_ESTRELLAS, 'max_value': MENSAJE_ESTRELLAS})
    comentario = forms.CharField(
        required=False, strip=True, max_length=MAX_COMENTARIO,
        error_messages={'max_length': MENSAJE_COMENTARIO_LARGO})

    def primer_error(self):
        """Un solo mensaje para mostrar como aviso: el de las estrellas primero."""
        for campo in ('estrellas', 'comentario'):
            if campo in self.errors:
                return self.errors[campo][0]
        return None
