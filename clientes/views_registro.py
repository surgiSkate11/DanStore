"""Registro libre de clientes en la tienda, con código al correo (Tienda T3, S2, S1).

Sin código válido no hay cuenta: el registro deja la cuenta pendiente y solo el código de 6 dígitos del correo la
activa. La empresa sale SIEMPRE del slug. Nada de esto toca `request.user`.
"""
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from tiendita_project.utils import obtener_ip_cliente

from . import registro, verificacion
from .cuentas import cuenta_de_la_sesion, iniciar_sesion
from .forms_tienda import RegistroTiendaForm
from .views_tienda import LIMITE_INGRESOS_POR_IP, _tienda


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='clientes.tienda_registro', key='ip', rate=LIMITE_INGRESOS_POR_IP, method='POST', block=True)
def tienda_registro(request, slug):
    """Nombre, teléfono, correo, cédula (opcional) y contraseña; luego el código que llega al correo."""
    empresa = _tienda(slug)
    if cuenta_de_la_sesion(request, empresa) is not None:
        return redirect('tienda_publica', slug=empresa.slug)
    # Tienda T3c: «Guardar mis datos» trae el pedido de invitado de ESTA sesión (nombre y teléfono ya escritos).
    venta = registro.pedido_de_invitado(request, empresa, request.POST.get('pedido') or request.GET.get('pedido'))
    inicial = {'nombre': venta.nombre_cliente, 'telefono': venta.telefono_contacto} if venta else None
    form = RegistroTiendaForm(request.POST or None, initial=inicial)
    if request.method == 'POST' and form.is_valid():
        try:
            cuenta, envio = registro.crear_cuenta_de_registro(
                empresa, form.cleaned_data, pendiente=True, ip=obtener_ip_cliente(request))
        except registro.CuentaYaExiste:
            form.add_error(None, registro.MENSAJE_NO_CREADA)
        else:
            registro.recordar_pendiente(request, cuenta)
            registro.recordar_pedido_en_registro(request, empresa, venta)
            if envio == 'enviado':
                messages.success(request, f'Te enviamos un código a {cuenta.email}.')
            else:
                messages.warning(request, 'No pudimos enviar el código. Pídelo de nuevo aquí abajo.')
            return redirect('tienda_registro_verificar', slug=empresa.slug)
    return render(request, 'tienda/cuenta.html', {'empresa': empresa, 'form': form, 'modo': 'registro',
                                                  'pedido': venta.token if venta else ''})


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='clientes.tienda_registro_verificar', key='ip', rate=LIMITE_INGRESOS_POR_IP, method='POST', block=True)
def tienda_registro_verificar(request, slug):
    """Confirma el código del correo (activa la cuenta y entra) o manda uno nuevo."""
    empresa = _tienda(slug)
    cuenta = registro.cuenta_pendiente(request, empresa)
    if cuenta is None:
        return redirect('tienda_registro', slug=empresa.slug)
    if request.method == 'POST':
        if request.POST.get('accion') == 'reenviar':
            if not registro.puede_reenviar(cuenta):
                messages.error(request, 'Espera un minuto antes de pedir otro código.')
            elif registro.enviar_codigo_seguro(cuenta) == 'enviado':
                messages.success(request, f'Te enviamos un código nuevo a {cuenta.email}.')
            else:
                messages.error(request, 'No pudimos enviar el código. Intenta de nuevo en unos minutos.')
        elif verificacion.verificar(cuenta, request.POST.get('codigo')):
            registro.activar(cuenta)
            registro.olvidar_pendiente(request, empresa)
            registro.ligar_pedido_en_registro(request, cuenta)
            iniciar_sesion(request, cuenta)
            messages.success(request, '¡Tu cuenta quedó activa! Ya puedes comprar con tus datos guardados.')
            return redirect('tienda_mi_cuenta', slug=empresa.slug)
        else:
            messages.error(request, 'El código no es correcto o venció. Pide uno nuevo.')
        return redirect('tienda_registro_verificar', slug=empresa.slug)
    return render(request, 'tienda/cuenta.html', {'empresa': empresa, 'modo': 'verificacion', 'correo': cuenta.email})
