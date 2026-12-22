import re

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


MENSAJE_WHATSAPP = ('Escribe el WhatsApp solo con números e incluye el código de país, '
                    'por ejemplo 593991234567.')
_REDES = (
    ('instagram_url', 'Instagram', 'https://instagram.com/tutienda'),
    ('facebook_url', 'Facebook', 'https://facebook.com/tutienda'),
    ('tiktok_url', 'TikTok', 'https://tiktok.com/@tutienda'),
    ('x_url', 'X (Twitter)', 'https://x.com/tutienda'),
    ('youtube_url', 'YouTube', 'https://youtube.com/@tutienda'),
    ('sitio_web', 'sitio web', 'https://tutienda.com'),
)


class DatosTiendaForm(forms.ModelForm):
    """Pulido T1 (S1): WhatsApp, redes y sitio web de UNA tienda; el nombre solo se edita en Perfil.

    El WhatsApp admite espacios, guiones, paréntesis y «+» al escribirlo y se guarda solo con números
    (de 8 a 15, como en wa.me). Cada enlace debe ser una dirección web completa. Todo es opcional.
    """

    class Meta:
        model = Empresa
        fields = ['telefono_whatsapp'] + [campo for campo, _, _ in _REDES]
        error_messages = {
            campo: {'invalid': f'El enlace de {nombre} no es válido. Escribe la dirección completa, '
                               f'por ejemplo {ejemplo}.',
                    'max_length': f'El enlace de {nombre} es demasiado largo.'}
            for campo, nombre, ejemplo in _REDES
        }
        error_messages['telefono_whatsapp'] = {'max_length': MENSAJE_WHATSAPP}

    def clean_telefono_whatsapp(self):
        texto = (self.cleaned_data.get('telefono_whatsapp') or '').strip()
        if not texto:
            return ''
        if not re.fullmatch(r'\+?[0-9 ()\-]+', texto):
            raise forms.ValidationError(MENSAJE_WHATSAPP)
        numeros = re.sub(r'\D', '', texto)
        if not 8 <= len(numeros) <= 15:
            raise forms.ValidationError(MENSAJE_WHATSAPP)
        return numeros
