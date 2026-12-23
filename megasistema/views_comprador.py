"""Cuenta única del comprador (F6–F8): registro con código al correo, ingreso, salida, perfil y textos legales.

El interruptor `AjustesMega.registro_abierto` (cerrado por defecto) cierra SOLO el alta de cuentas nuevas: con él
cerrado, `registro` y `verificar` responden 404 salvo al superadmin, que los ve como vista previa. Quien ya tiene
cuenta sigue pudiendo ingresar, salir, ver su cuenta y sus pedidos, descargar sus datos, eliminarla, desvincular
negocios y revocar promociones; los términos y la privacidad se ven siempre. Ninguna vista toca `request.user`,
`tienda_cliente_<id>` ni `clientes.Cliente`.
"""
from functools import wraps

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit

from empresas.models import Empresa
from empresas.modulos import tienda_abierta
from tiendita_project.utils import obtener_ip_cliente
from usuarios.utils import es_superadmin
from ventas.pedidos import estado_para_cliente

from . import codigos, compradores, consentimientos, enlace
from .forms import EnlazarNegocioForm, IngresoCompradorForm, PerfilCompradorForm, RegistroCompradorForm
from .models import AjustesMega, Comprador

LIMITE_POR_IP = '10/m'
LIMITE_ENLACES_POR_COMPRADOR = '20/h'
PEDIDOS_POR_PAGINA = 20
MENSAJE_REGISTRO = 'Si el correo puede registrarse, te enviamos un código de 6 dígitos.'
MENSAJE_CODIGO = 'El código no es correcto o venció. Pide uno nuevo.'
MENSAJE_ESPERA = 'Espera un minuto antes de pedir otro código.'
MENSAJE_CREDENCIALES = 'Correo o contraseña incorrectos.'


def registro_abierto(vista):
    """El interruptor del ALTA de cuentas nuevas: cerrado, 404 para todos menos el superadmin (vista previa)."""
    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if AjustesMega.registro_comprador_abierto():
            request.vista_previa = False
        elif es_superadmin(request.user):
            request.vista_previa = True
        else:
            raise Http404('Página no encontrada')
        return vista(request, *args, **kwargs)
    return envuelta


def _pagina(request, plantilla, **contexto):
    # Solo `registro` y `verificar` pasan por el interruptor y pueden ser vista previa del superadmin.
    return render(request, plantilla, {'vista_previa': getattr(request, 'vista_previa', False), **contexto})


@never_cache
@registro_abierto
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='megasistema.comprador_registro', key='ip', rate=LIMITE_POR_IP, method='POST', block=True)
def registro(request):
    """Nombre, correo, teléfono (opcional), contraseña y la casilla de términos. Luego, el código que llega al correo.

    La respuesta es la misma haya o no una cuenta con ese correo: no se revela quién está registrado.
    """
    if compradores.comprador_de_la_sesion(request) is not None:
        return redirect('comprador_cuenta')
    form = RegistroCompradorForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        datos = form.cleaned_data
        puede_enviar = compradores.puede_enviar_codigo(datos['email'])
        comprador = compradores.iniciar_registro(datos['email'])
        if comprador is not None and puede_enviar:
            codigos.enviar_codigo(comprador)  # un fallo del correo se arregla pidiendo otro código
        # Lo que escribió queda en SU navegador y se guarda al verificar; un segundo registro del mismo correo no lo pisa.
        compradores.recordar_registro(request, datos)
        messages.success(request, MENSAJE_REGISTRO)
        return redirect('comprador_verificar')
    return _pagina(request, 'megasistema/comprador/registro.html', form=form)


@never_cache
@registro_abierto
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='megasistema.comprador_verificar', key='ip', rate=LIMITE_POR_IP, method='POST', block=True)
def verificar(request):
    """Confirma el código (activa la cuenta y entra) o manda uno nuevo. Solo con un registro en curso en este navegador."""
    registro_datos = compradores.registro_en_curso(request)
    if registro_datos is None:
        return redirect('comprador_registro')
    correo = registro_datos['email']
    if request.method == 'POST':
        if request.POST.get('accion') == 'reenviar':
            if compradores.puede_enviar_codigo(correo):
                pendiente = Comprador.objects.filter(
                    email=correo, verificado_en__isnull=True, eliminado_en__isnull=True).first()
                if pendiente is not None:
                    codigos.enviar_codigo(pendiente)
                messages.success(request, MENSAJE_REGISTRO)
            else:
                messages.error(request, MENSAJE_ESPERA)
        else:
            comprador = codigos.verificar(correo, request.POST.get('codigo'), registro_datos)
            if comprador is not None:
                compradores.iniciar_sesion(request, comprador)
                messages.success(request, '¡Tu cuenta quedó activa! Ya puedes usar tu cuenta del comprador.')
                return redirect('comprador_cuenta')
            messages.error(request, MENSAJE_CODIGO)
        return redirect('comprador_verificar')
    return _pagina(request, 'megasistema/comprador/verificar.html', correo=correo)


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='megasistema.comprador_ingresar', key='ip', rate=LIMITE_POR_IP, method='POST', block=True)
def ingresar(request):
    """Correo y contraseña. El mismo mensaje para cualquier fallo; nunca dice si el correo existe."""
    if compradores.comprador_de_la_sesion(request) is not None:
        return redirect('comprador_cuenta')
    form = IngresoCompradorForm(request.POST if request.method == 'POST' else None)
    error = None
    if request.method == 'POST':
        comprador = None
        if form.is_valid():
            comprador = compradores.autenticar(form.cleaned_data['email'], form.cleaned_data['password'])
        if comprador is not None:
            compradores.iniciar_sesion(request, comprador)
            return redirect('comprador_cuenta')
        error = MENSAJE_CREDENCIALES
    puede_registrarse = AjustesMega.registro_comprador_abierto() or es_superadmin(request.user)
    return _pagina(request, 'megasistema/comprador/ingresar.html', form=form, error=error,
                   puede_registrarse=puede_registrarse)


@never_cache
@require_POST
def salir(request):
    """Solo por POST. Quita únicamente `comprador_id`: no cierra la sesión de ninguna tienda ni la del panel."""
    compradores.cerrar_sesion(request)
    return redirect('comprador_ingresar')


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='megasistema.comprador_cuenta', key='ip', rate=LIMITE_POR_IP, method='POST', block=True)
def cuenta(request):
    """Perfil mínimo del comprador con sesión: nombre y teléfono editables, correo de solo lectura. Solo los suyos."""
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None:
        return redirect('comprador_ingresar')
    form = PerfilCompradorForm(request.POST if request.method == 'POST' else None,
                               initial={'nombre': comprador.nombre, 'telefono': comprador.telefono})
    if request.method == 'POST' and form.is_valid():
        comprador.nombre = form.cleaned_data['nombre']
        comprador.telefono = form.cleaned_data['telefono']
        comprador.save(update_fields=['nombre', 'telefono'])
        messages.success(request, 'Guardamos tus datos.')
        return redirect('comprador_cuenta')
    return _pagina(request, 'megasistema/comprador/cuenta.html', form=form, comprador=comprador,
                   negocios=[{'vinculo': v, 'empresa': v.empresa, 'promociones': enlace.promociones_vigentes(v)}
                             for v in enlace.negocios_vinculados(comprador)])


@never_cache
@require_http_methods(['GET', 'HEAD'])
def terminos(request):
    return _pagina(request, 'megasistema/comprador/terminos.html', version=consentimientos.VERSION_TEXTOS)


@never_cache
@require_http_methods(['GET', 'HEAD'])
def privacidad(request):
    return _pagina(request, 'megasistema/comprador/privacidad.html', version=consentimientos.VERSION_TEXTOS)


def clave_del_comprador(group, request):
    """Clave del límite por comprador (además del límite por IP): cambiar de IP no reinicia los intentos.

    Sin sesión de comprador la clave es la IP (nunca una constante compartida: unos visitantes anónimos no pueden
    agotar el límite de otros).
    """
    comprador_id = request.session.get(compradores.CLAVE_SESION)
    return str(comprador_id) if comprador_id else f'anonimo:{obtener_ip_cliente(request)}'



@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@ratelimit(group='megasistema.comprador_enlazar', key='ip', rate=LIMITE_POR_IP, method='POST', block=True)
@ratelimit(group='megasistema.comprador_enlazar_comprador', key=clave_del_comprador,
           rate=LIMITE_ENLACES_POR_COMPRADOR, method='POST', block=True)
def enlazar(request, slug):
    """Vincula la cuenta que el comprador YA tenía en un negocio: solo con las credenciales de ese negocio.

    El negocio sale del slug de la URL y el comprador, de la sesión: nada de lo que mande el formulario los cambia.
    """
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None:
        return redirect('comprador_ingresar')
    empresa = get_object_or_404(Empresa, slug=slug)
    if not tienda_abierta(empresa):
        raise Http404('Página no encontrada')
    if request.method != 'POST':
        if enlace.vinculo_activo(comprador, empresa) is not None:
            messages.info(request, f'Ya vinculaste tu cuenta con {empresa.nombre}.')
            return redirect('comprador_pedidos')
        return _pagina(request, 'megasistema/comprador/enlazar.html', empresa=empresa, error=None)
    form = EnlazarNegocioForm(request.POST)
    datos = form.cleaned_data if form.is_valid() else {}
    resultado = enlace.enlazar_cuenta_existente(
        comprador, empresa, datos.get('usuario', ''), datos.get('password', ''), bool(datos.get('acepto_enlace')))
    if resultado.ok:
        messages.success(request, f'Listo: ya ves los pedidos de {empresa.nombre} en tu cuenta.')
        return redirect('comprador_pedidos')
    return _pagina(request, 'megasistema/comprador/enlazar.html', empresa=empresa, error=resultado.mensaje)


@never_cache
@require_http_methods(['GET', 'HEAD'])
def pedidos(request):
    """«Mis pedidos» global, solo lectura: los de las cuentas vinculadas y vigentes del comprador, de todos sus negocios."""
    comprador = compradores.comprador_de_la_sesion(request)
    if comprador is None:
        return redirect('comprador_ingresar')
    pagina = Paginator(enlace.pedidos_del_comprador(comprador), PEDIDOS_POR_PAGINA).get_page(request.GET.get('pagina'))
    filas = [{'venta': v, 'estado': estado_para_cliente(v),
              'url': reverse('pedido_publico', args=[v.empresa.slug, v.token]) if v.canal == 'tienda' else ''}
             for v in pagina.object_list]
    return _pagina(request, 'megasistema/comprador/pedidos.html', pagina=pagina, filas=filas)
