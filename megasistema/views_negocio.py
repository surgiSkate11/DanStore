"""Pantalla del DUEÑO del negocio dentro del mega sistema (F5): la ubicación de su local en el mapa.

Misma protección que las demás pantallas de la tienda en línea (`login_required` + `requiere_modulo('tienda',
accion='editar')`): entra el dueño y el empleado cuyo cargo puede editar la tienda; un superadmin es redirigido a su
panel. El negocio sale SIEMPRE de la petición (`request.empresa`), nunca del formulario, y la pantalla solo escribe
`FichaMega.latitud` y `FichaMega.longitud` (nunca `activo`, ni categoría, ni descripción).
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from empresas.mixins import requiere_modulo

from . import ubicacion
from .forms import UbicacionNegocioForm
from .models import FichaMega


@login_required
@requiere_modulo('tienda', accion='editar')
@require_http_methods(['GET', 'POST'])
def ubicacion_del_negocio(request):
    empresa = request.empresa
    if empresa is None:
        raise Http404('No hay un negocio activo.')
    if request.method == 'POST':
        form = UbicacionNegocioForm(request.POST)
        if form.is_valid():
            try:
                ubicacion.guardar(empresa, form.cleaned_data['latitud'], form.cleaned_data['longitud'])
            except ValidationError as error:
                form.add_error(None, error.messages[0])
            else:
                if form.cleaned_data['latitud'] is None:
                    messages.success(request, 'Ubicación del negocio quitada.')
                else:
                    messages.success(request, 'Ubicación del negocio guardada.')
                return redirect('negocio_mega_ubicacion')
        messages.error(request, 'Revisa la ubicación: hay datos incorrectos.')
    else:
        ficha = FichaMega.objects.filter(empresa=empresa).first()
        form = UbicacionNegocioForm(initial={
            'latitud': ubicacion.como_texto(ficha.latitud if ficha else None),
            'longitud': ubicacion.como_texto(ficha.longitud if ficha else None)})
    return render(request, 'megasistema/negocio/ubicacion.html', {'empresa': empresa, 'form': form})
