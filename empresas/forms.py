from django import forms

from .models import CuentaBancaria, Empresa, HorarioAtencion, AjustesTienda

MENSAJE_UMBRAL_STOCK = 'El umbral de poco stock debe ser un número entero entre 1 y 1000.'


class UmbralStockBajoForm(forms.ModelForm):
    """Umbral de "poco stock" de la configuración de la tienda (solo ese campo, siempre de la empresa del usuario).

    Regla: entero entre 1 y 1000; vacío, 0, negativo, decimal o texto se rechazan con un solo mensaje.
    """

    class Meta:
        model = Empresa
        fields = ['umbral_stock_bajo']
        error_messages = {
            'umbral_stock_bajo': {
                'required': MENSAJE_UMBRAL_STOCK, 'invalid': MENSAJE_UMBRAL_STOCK,
                'min_value': MENSAJE_UMBRAL_STOCK, 'max_value': MENSAJE_UMBRAL_STOCK,
            },
        }


class HorarioDiaForm(forms.ModelForm):
    """Un día de la sección "Horarios de atención" de Mi Perfil.

    Solo expone abierto, apertura y cierre. La empresa y el día salen de la instancia que arma
    `HorariosSemanaForm` (siempre de la empresa del usuario), nunca del POST. La regla "cierre
    posterior a apertura" es la del modelo (`HorarioAtencion.clean`).
    """

    class Meta:
        model = HorarioAtencion
        fields = ['abierto', 'apertura', 'cierre']
        widgets = {
            'abierto': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'apertura': forms.TimeInput(format='%H:%M', attrs={'type': 'time', 'class': 'form-control'}),
            'cierre': forms.TimeInput(format='%H:%M', attrs={'type': 'time', 'class': 'form-control'}),
        }
        error_messages = {
            'apertura': {'invalid': 'Ingresa una hora válida.'},
            'cierre': {'invalid': 'Ingresa una hora válida.'},
        }

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('abierto'):
            # Cerrado: las horas pueden venir vacías; si vienen mal escritas no importan.
            for campo in ('apertura', 'cierre'):
                self.errors.pop(campo, None)
                cleaned[campo] = cleaned.get(campo)
        return cleaned

    @property
    def nombre_dia(self):
        return self.instance.get_dia_semana_display()


class HorariosSemanaForm:
    """Los 7 días de UNA empresa como 7 formularios con prefijo h0..h6.

    La empresa la fija quien construye el formulario (request.empresa); el POST no trae ni
    acepta ids de fila ni de empresa: cada día se busca por (empresa, día).
    """

    def __init__(self, empresa, data=None):
        self.empresa = empresa
        self.dias = [
            HorarioDiaForm(data, instance=horario, prefix=f'h{horario.dia_semana}')
            for horario in HorarioAtencion.semana(empresa)
        ]

    def is_valid(self):
        # Se validan todos los días (sin cortar en el primer error) para mostrar todos los mensajes.
        resultados = [dia.is_valid() for dia in self.dias]
        return all(resultados)

    def save(self):
        for dia in self.dias:
            horario = dia.save(commit=False)
            horario.empresa = self.empresa  # nunca la que venga en el POST
            horario.save()


class CuentaBancariaForm(forms.ModelForm):
    """Alta y edición de una cuenta del negocio. La empresa NO es un campo: la pone la vista (S9)."""

    class Meta:
        model = CuentaBancaria
        fields = ['banco', 'tipo', 'numero', 'titular', 'activa']


class DisenoTiendaForm(forms.ModelForm):
    """Tienda T7 (S10, S11): tema, tipografía, variantes, animaciones y dominio propio (este último sin activar)."""

    class Meta:
        model = AjustesTienda
        fields = ['tema', 'tipografia', 'tarjetas', 'portada', 'animaciones', 'dominio_personalizado']
        widgets = {'tema': forms.RadioSelect, 'tipografia': forms.RadioSelect, 'tarjetas': forms.RadioSelect,
                   'portada': forms.RadioSelect}

    def clean_dominio_personalizado(self):
        return (self.cleaned_data.get('dominio_personalizado') or '').strip().lower() or None
