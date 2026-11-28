"""Formulario del pedido público de la tienda (Sprint 1, T3: S2, S4, S14, S15).

Solo valida la forma de los datos. Las reglas del negocio (dirección del domicilio, efectivo solo con retiro,
fecha y hora de entrega) las aplica `Venta.clean()` desde `pedidos.crear_pedido_tienda`, para no duplicarlas.
"""
import re

from django import forms

from ventas.models import Venta

CEDULA_VALIDA = re.compile(r'^[0-9A-Za-z-]{5,20}$')
METODOS_PUBLICOS = [('transferencia', 'Transferencia'), ('efectivo', 'Efectivo al retirar')]


class PedidoPublicoForm(forms.Form):
    nombre = forms.CharField(
        max_length=200, label='Nombre',
        error_messages={'required': 'Escribe tu nombre.', 'max_length': 'El nombre es demasiado largo.'},
    )
    telefono = forms.CharField(
        max_length=30, label='Teléfono',
        error_messages={'required': 'Escribe tu teléfono.', 'max_length': 'El teléfono es demasiado largo.'},
    )
    cedula = forms.CharField(max_length=20, required=False, label='Cédula (opcional)')
    tipo_entrega = forms.ChoiceField(
        choices=Venta.TIPO_ENTREGA_CHOICES, label='Tipo de entrega',
        error_messages={
            'required': 'Elige retiro o entrega a domicilio.',
            'invalid_choice': 'Elige retiro o entrega a domicilio.',
        },
    )
    direccion_entrega = forms.CharField(max_length=500, required=False, label='Dirección de entrega')
    # Opcional aquí: Venta.clean() la exige para los pedidos ("Elige la fecha y hora de entrega.").
    fecha_hora_entrega = forms.DateTimeField(
        required=False, label='Fecha y hora de entrega',
        error_messages={'invalid': 'La fecha y hora de entrega no es válida.'},
    )
    metodo_pago = forms.ChoiceField(
        choices=METODOS_PUBLICOS, label='Método de pago',
        error_messages={
            'required': 'Elige cómo vas a pagar.',
            'invalid_choice': 'Elige transferencia o efectivo al retirar.',
        },
    )

    def clean_nombre(self):
        return ' '.join(self.cleaned_data['nombre'].split())

    def clean_telefono(self):
        return self.cleaned_data['telefono'].strip()

    def clean_cedula(self):
        cedula = self.cleaned_data.get('cedula', '').strip()
        if cedula and not CEDULA_VALIDA.match(cedula):
            raise forms.ValidationError('La cédula solo puede tener letras y números (de 5 a 20 caracteres).')
        return cedula

    def clean_direccion_entrega(self):
        return self.cleaned_data.get('direccion_entrega', '').strip()
