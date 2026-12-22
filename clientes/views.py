import json
import csv
import logging
from datetime import timedelta
from django.http import JsonResponse, HttpResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.db.models import Sum, Count, Q
from django.utils import timezone
from ventas.models import ESTADOS_COBRADOS, Venta, DetalleVenta
from ventas.models import RUCS_CONSUMIDOR_FINAL
from productos.models import Producto
from .models import Cliente
from .forms import MENSAJE_CEDULA_YA_REGISTRADA, ClienteForm
from empresas.mixins import requiere_modulo
from tiendita_project.utils import form_errors_to_messages

logger = logging.getLogger(__name__)


def clientes_de_empresa(empresa):
    """Clientes de la empresa, sin el consumidor final: es una sola fila compartida por todas."""
    if not empresa:
        # filter(empresas=None) devolvería los clientes sin empresa.
        return Cliente.objects.none()
    return Cliente.objects.filter(empresas=empresa).exclude(ruc_cedula__in=RUCS_CONSUMIDOR_FINAL)


@login_required
@requiere_modulo('clientes', accion='crear')
def api_crear_cliente(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            
            # Usar el formulario para centralizar las validaciones (letras, números, longitudes)
            form = ClienteForm(data, empresa=request.empresa)
            
            if form.is_valid():
                ruc_cedula = form.cleaned_data['ruc_cedula']
                
                # Reutilizar únicamente clientes ya asociados a esta empresa.
                cliente = Cliente.objects.filter(
                    ruc_cedula=ruc_cedula,
                    empresas=request.empresa,
                ).first()
                
                if not cliente and Cliente.objects.filter(ruc_cedula=ruc_cedula).exists():
                    return JsonResponse({
                        'success': False,
                        'error': MENSAJE_CEDULA_YA_REGISTRADA
                    }, status=409)

                if not cliente:
                    cliente = form.save(commit=False)
                    cliente.save()
                    
                # Asociación multitenant
                if hasattr(request, 'empresa') and request.empresa:
                    cliente.empresas.add(request.empresa)
                
                return JsonResponse({'success': True, 'id': cliente.id, 'nombre': cliente.nombre, 'ruc_cedula': cliente.ruc_cedula, 'telefono': cliente.telefono})
            else:
                # Si el formulario no es válido, devolver los errores al frontend
                errores = {campo: mensajes[0] for campo, mensajes in form.errors.items()}
                return JsonResponse({'success': False, 'error': errores}, status=400)
                
        except Exception as e:
            logger.exception('Error inesperado en api_crear_cliente (empresa %s, usuario %s)', getattr(getattr(request, 'empresa', None), 'id', None), request.user.id)
            return JsonResponse({'success': False, 'error': 'Ocurrió un error inesperado. Intenta nuevamente o contacta al administrador.'}, status=500)
    return JsonResponse({'error': 'Método no permitido'}, status=405)

@login_required
@requiere_modulo('clientes')
def lista_clientes(request):
    """Dashboard unificado de clientes: top compradores, directorio y control de deudas."""
    empresa = getattr(request, 'empresa', None)
    
    if not empresa:
        return render(request, 'clientes/lista_clientes.html', {
            'clientes_data': [], 'clientes_incompletos': [], 'total_clientes': 0,
            'total_ventas': 0, 'total_deudas': 0, 'clientes_con_deuda': 0
        })
        
    clientes_qs = clientes_de_empresa(empresa)
    # OPTIMIZACIÓN DE MEMORIA RAM: Traer máximo los últimos 20 para no saturar la vista web
    clientes_incompletos = clientes_qs.filter(ruc_cedula__startswith='SYS-').order_by('-creado_en')[:20]
    
    # 1. Agrupar métricas de ventas por cliente (Top compradores)
    ventas_agrupadas = Venta.objects.filter(empresa=empresa, estado__in=ESTADOS_COBRADOS).values('cliente_id').annotate(
        total=Sum('total'),
        cantidad=Count('id')
    )
    metricas_ventas = {v['cliente_id']: {'total': v['total'] or 0, 'cantidad': v['cantidad']} for v in ventas_agrupadas}
    
    # OPTIMIZACIÓN: Delegar sumatoria de deudas a la Base de Datos
    deudas_agrupadas = Producto.objects.filter(empresa=empresa, estado='reservado', vendido_a__isnull=False).exclude(vendido_a='').values('vendido_a').annotate(total=Sum('precio'))
    deudas_dict = {d['vendido_a']: float(d['total'] or 0) for d in deudas_agrupadas}
        
    clientes_data = []
    total_deuda_general = 0
    total_ventas_general = 0
    
    for c in clientes_qs:
        v_data = metricas_ventas.get(c.id, {'total': 0, 'cantidad': 0})
        deuda = deudas_dict.get(c.nombre, 0)
        
        total_deuda_general += deuda
        total_ventas_general += v_data['total']
        
        clientes_data.append({
            'cliente': c,
            'total_comprado': v_data['total'],
            'cantidad_compras': v_data['cantidad'],
            'deuda': deuda
        })
        
    # Ordenar por total comprado (Ranking Top)
    clientes_data.sort(key=lambda x: x['total_comprado'], reverse=True)
    for i, data in enumerate(clientes_data):
        data['ranking'] = i + 1
        
    context = {
        'clientes_data': clientes_data,
        'clientes_incompletos': clientes_incompletos,
        'total_clientes': len(clientes_data),
        'total_ventas': total_ventas_general,
        'total_deudas': total_deuda_general,
        'clientes_con_deuda': sum(1 for c in clientes_data if c['deuda'] > 0)
    }
    return render(request, 'clientes/lista_clientes.html', context)


def _vincular_referidor_desde_caja(request, cliente, cuenta, cuenta_nueva):
    """Referidos R1b (S5): «Código de quien lo recomendó». Solo liga cuentas recién creadas; un código malo avisa
    con un toast pero nunca impide crear al cliente."""
    texto = (request.POST.get('codigo_referido') or '').strip()[:40]
    if not texto:
        return
    from referidos.servicio import RegistroRechazado, primer_nombre, vincular_desde_caja
    if cuenta is None:
        messages.error(request, 'No se aplicó el código de referido: este cliente no tiene cuenta en la tienda.')
        return
    try:
        referido = vincular_desde_caja(request.empresa, cuenta, texto, cuenta_nueva)
    except RegistroRechazado as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f'Cliente «{cliente.nombre}» referido por {primer_nombre(referido.referidor)}.')


@login_required
@requiere_modulo('clientes', accion='crear')
def crear_cliente(request):
    """Crea un cliente. Página completa o, por AJAX (cabecera o ?modal=1), el modal de Clientes (Pulido T3):
    GET devuelve solo el formulario y POST responde JSON ({ok, id, mensaje} o {ok: False, errores} con 400)."""
    modal = (request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('modal') == '1')
    if request.method == 'POST':
        form = ClienteForm(request.POST, empresa=request.empresa)
        if form.is_valid():
            # La validación de unicidad ahora está en el form. Simplemente guardamos.
            cliente = form.save()
            mensaje = f'Cliente "{cliente.nombre}" creado exitosamente.'
            messages.success(request, mensaje)

            # Asociar la empresa (multitenancy)
            if hasattr(request, 'empresa') and request.empresa:
                cliente.empresas.add(request.empresa)
                # Tienda T10: su cuenta de la tienda se crea sola; la clave temporal sale en su próxima factura.
                from clientes.cuentas import asegurar_acceso_tienda
                from clientes.models import CuentaCliente, normalizar_cedula
                from ventas.auditoria import auditar
                existia = CuentaCliente.objects.filter(
                    empresa=request.empresa, cedula=normalizar_cedula(cliente.ruc_cedula)).exists()
                cuenta, codigo = asegurar_acceso_tienda(request.empresa, cliente)
                if codigo:
                    auditar(request.empresa, request.user, 'acceso_tienda', cuenta,
                            f'Clave temporal de la tienda para {cliente.nombre}', {'origen': 'automatico'})
                _vincular_referidor_desde_caja(request, cliente, cuenta, cuenta_nueva=cuenta is not None and not existia)

            if modal:
                # El aviso queda en la sesión: la lista lo muestra como toast al recargarse.
                return JsonResponse({'ok': True, 'id': cliente.pk, 'mensaje': mensaje})
            return redirect('lista_clientes')
        elif modal:
            errores = {campo: [str(e) for e in lista] for campo, lista in form.errors.items()}
            return JsonResponse({'ok': False, 'errores': errores}, status=400)
        else:
            form_errors_to_messages(request, form)
    else:
        form = ClienteForm(empresa=request.empresa)

    from referidos.servicio import programa_activo
    contexto = {'form': form, 'pedir_codigo_referido': programa_activo(getattr(request, 'empresa', None)) is not None}
    if modal:
        return render(request, 'clientes/_form_cliente.html', dict(contexto, en_modal=True))

    return render(request, 'clientes/crear_cliente.html', contexto)

@login_required
@requiere_modulo('clientes')
def detalle_cliente(request, cliente_id):
    """Muestra la información de un cliente específico y su historial de compras."""
    empresa = getattr(request, 'empresa', None)
    cliente = get_object_or_404(clientes_de_empresa(empresa), id=cliente_id)

    # Obtener todas las ventas del cliente
    ventas_cliente = Venta.objects.filter(cliente=cliente, empresa=empresa, estado__in=ESTADOS_COBRADOS)

    # Lógica de filtrado por fecha
    filtro = request.GET.get('filtro', 'todos')
    fecha_inicio = request.GET.get('fecha_inicio')
    fecha_fin = request.GET.get('fecha_fin')
    today = timezone.now().date()

    if filtro == 'hoy':
        ventas_filtradas = ventas_cliente.filter(fecha__date=today)
    elif filtro == 'semana':
        start_of_week = today - timedelta(days=today.weekday())
        ventas_filtradas = ventas_cliente.filter(fecha__date__gte=start_of_week)
    elif filtro == 'mes':
        ventas_filtradas = ventas_cliente.filter(fecha__year=today.year, fecha__month=today.month)
    elif filtro == 'año':
        ventas_filtradas = ventas_cliente.filter(fecha__year=today.year)
    elif filtro == 'personalizado' and fecha_inicio and fecha_fin:
        ventas_filtradas = ventas_cliente.filter(fecha__date__range=[fecha_inicio, fecha_fin])
    else:
        ventas_filtradas = ventas_cliente

    # Obtener los productos de las ventas filtradas
    # OPTIMIZACIÓN: Cargar tipo de producto pre-asociado
    detalles_venta = DetalleVenta.objects.filter(venta__in=ventas_filtradas).select_related('producto', 'producto__tipo_producto')
    productos_comprados = [d.producto for d in detalles_venta]

    context = {
        'cliente': cliente,
        'productos': productos_comprados,
        'total_gastado': ventas_filtradas.aggregate(total=Sum('total'))['total'] or 0,
        'cantidad_productos': len(productos_comprados),
        'filtro_actual': filtro,
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'today': today,
    }
    # Tienda T9: estado de la cuenta de la tienda de este cliente en ESTA empresa (sin cuenta, pendiente o activa).
    from clientes.cuentas import codigo_vigente, normalizar_cedula
    from clientes.models import CuentaCliente
    cuenta_tienda = CuentaCliente.objects.filter(empresa=empresa, cedula=normalizar_cedula(cliente.ruc_cedula)).first()
    context['cuenta_tienda'] = cuenta_tienda
    context['cuenta_tienda_pendiente'] = bool(cuenta_tienda and not cuenta_tienda.tiene_contrasena)
    context['cuenta_tienda_codigo_vigente'] = bool(cuenta_tienda and codigo_vigente(cuenta_tienda))
    # Referidos R0b: cupones de esta cuenta en ESTA empresa (el estado vencido se calcula; el código nunca se muestra).
    if cuenta_tienda:
        from cupones.models import Cupon
        context['cupones'] = list(Cupon.objects.filter(empresa=empresa, cuenta=cuenta_tienda)
                                  .prefetch_related('productos')[:50])
        context['productos_para_cupon'] = Producto.objects.filter(
            empresa=empresa, estado='disponible', stock__gt=0).order_by('nombre').only('id', 'nombre', 'stock')[:300]
        # Referidos R3: quién lo refirió, a quién refirió, progreso y premios (solo con la cuenta de ESTA empresa).
        from referidos.ficha import datos_de_ficha
        datos_referidos = datos_de_ficha(empresa, cuenta_tienda)
        if datos_referidos is not None:
            context['referidos_ficha'] = datos_referidos
    return render(request, 'clientes/detalle_cliente.html', context)

@login_required
@requiere_modulo('clientes')
def editar_cliente(request, cliente_id):
    """Permite editar los datos de un cliente temporal o existente."""
    empresa = getattr(request, 'empresa', None)
    cliente = get_object_or_404(clientes_de_empresa(empresa), id=cliente_id)

    if request.method == 'POST':
        form = ClienteForm(request.POST, instance=cliente, empresa=request.empresa)
        if form.is_valid():
            # La validación de unicidad ahora está en el form.
            form.save()
            messages.success(request, f'La información de "{cliente.nombre}" ha sido actualizada.')
            return redirect('lista_clientes')
        else:
            form_errors_to_messages(request, form)
    else:
        form = ClienteForm(instance=cliente, empresa=request.empresa)

    context = {
        'form': form,
        'cliente': cliente
    }
    return render(request, 'clientes/editar_cliente.html', context)


@login_required
@requiere_modulo('clientes', accion='eliminar')
def eliminar_cliente(request, cliente_id):
    """Elimina un cliente de forma segura, preservando el historial si es necesario."""
    if request.method == 'POST':
        empresa = getattr(request, 'empresa', None)
        cliente = get_object_or_404(clientes_de_empresa(empresa), id=cliente_id)
        
        ventas_count = Venta.objects.filter(cliente=cliente, empresa=empresa).count()
        nombre = cliente.nombre
        
        # Desvincular de la empresa en lugar de un borrado forzado para proteger la contabilidad
        cliente.empresas.remove(empresa)
        
        # Intentar borrar el registro global si ya no pertenece a ninguna empresa y no tiene ventas
        if cliente.empresas.count() == 0 and not Venta.objects.filter(cliente=cliente).exists():
            cliente.delete()
            messages.success(request, f'El cliente "{nombre}" ha sido eliminado completamente del sistema.')
        else:
            if ventas_count > 0:
                messages.success(request, f'El cliente "{nombre}" fue ocultado del directorio. Su historial de {ventas_count} venta(s) se conserva para tus reportes.')
            else:
                messages.success(request, f'El cliente "{nombre}" ha sido removido de tu directorio.')
                
        return redirect('lista_clientes')
    return redirect('lista_clientes')


@login_required
@requiere_modulo('clientes')
def exportar_clientes_csv(request):
    """Exportación profesional de datos para el Tenant"""
    empresa = getattr(request, 'empresa', None)
    if not empresa:
        messages.error(request, "No tienes una empresa activa.")
        return redirect('lista_clientes')
        
    # Configurar la respuesta HTTP para descargar un archivo
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    filename = f'clientes_{empresa.slug}_{timezone.now().strftime("%Y%m%d")}.csv'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    
    # Escribir CSV
    response.write(u'\ufeff'.encode('utf8'))  # Forzar codificación UTF-8
    writer = csv.writer(response)
    
    # --- TÍTULOS SUPERIORES CSV ---
    writer.writerow([f"DIRECTORIO DE CLIENTES - {empresa.nombre.upper()}"])
    writer.writerow([f"Fecha de exportación: {timezone.now().strftime('%Y-%m-%d %H:%M')}"])
    writer.writerow([])
    
    writer.writerow(['Nombre', 'RUC/Cédula', 'Teléfono', 'Email', 'Total Gastado', 'Fecha de Registro'])
    
    # OPTIMIZACIÓN: Calcular el total gastado de TODOS los clientes en 1 sola consulta
    clientes = clientes_de_empresa(empresa).annotate(
        total_gastado=Sum('ventas__total', filter=Q(ventas__empresa=empresa) & Q(ventas__estado__in=ESTADOS_COBRADOS))
    )
    
    for c in clientes:
        total_gastado = c.total_gastado or 0
        writer.writerow([c.nombre, c.ruc_cedula, c.telefono, c.email, total_gastado, c.creado_en.strftime("%Y-%m-%d")])
        
    return response

def _volver_a(request, empresa, cliente):
    """Al detalle de la venta (si es de esta empresa) o a la ficha del cliente. Nunca a una URL externa."""
    venta_id = request.POST.get('venta_id', '')
    if venta_id.isascii() and venta_id.isdecimal() and Venta.objects.filter(pk=int(venta_id), empresa=empresa).exists():
        return redirect('detalle_venta', venta_id=int(venta_id))
    return redirect('detalle_cliente', cliente_id=cliente.pk)


@login_required
@requiere_modulo('clientes', accion='crear')
@require_POST
def dar_acceso_tienda(request, cliente_id):
    """Tienda T8/T9 (S12-S14): el personal da acceso a la tienda en línea (o lo recupera) con la cédula del cliente.

    No se entrega ninguna contraseña: se genera una clave temporal de un solo uso (vence en 7 días) que sale en la
    factura; con ella el cliente entra y crea su propia contraseña. Todo queda en la empresa del usuario.
    """
    from clientes.cuentas import AccesoRechazado, dar_acceso_desde_caja, formatear_codigo
    from empresas.modulos import empresa_tiene_modulo
    from ventas.auditoria import auditar

    empresa = request.empresa
    cliente = get_object_or_404(Cliente.objects.filter(empresas=empresa), pk=cliente_id)
    volver = _volver_a(request, empresa, cliente)
    if not empresa_tiene_modulo(empresa, 'tienda'):
        messages.warning(request, 'Tu plan no incluye la tienda en línea.')
        return volver
    try:
        cuenta, codigo, restablecida = dar_acceso_desde_caja(empresa, cliente)
    except AccesoRechazado as error:
        messages.warning(request, str(error))
        return volver
    accion = 'acceso_tienda_restablecido' if restablecida else 'acceso_tienda'
    auditar(empresa, request.user, accion, cuenta, f'Clave temporal de la tienda para {cliente.nombre}',
            {'origen': cuenta.origen})  # nunca se registra la clave
    vence = timezone.localtime(cuenta.codigo_vence).strftime('%d/%m/%Y')
    inicio = 'Clave temporal nueva lista.' if restablecida else 'Acceso a la tienda listo.'
    messages.success(request, f'{inicio} Usuario: la cédula del cliente. Clave temporal: {formatear_codigo(codigo)} '
                              f'(vence el {vence}). Sale impresa en su factura.')
    return volver


@login_required
@requiere_modulo('clientes', accion='editar')
@require_POST
def estado_acceso_tienda(request, cliente_id):
    """Tienda T9: desactivar o reactivar la cuenta de la tienda de un cliente de ESTA empresa."""
    from clientes.cuentas import normalizar_cedula
    from clientes.models import CuentaCliente
    from ventas.auditoria import auditar

    empresa = request.empresa
    cliente = get_object_or_404(Cliente.objects.filter(empresas=empresa), pk=cliente_id)
    cuenta = get_object_or_404(CuentaCliente, empresa=empresa, cedula=normalizar_cedula(cliente.ruc_cedula))
    cuenta.activa = request.POST.get('activa') == '1'
    cuenta.save(update_fields=['activa'])
    auditar(empresa, request.user, 'acceso_tienda_' + ('reactivado' if cuenta.activa else 'desactivado'), cuenta,
            f'Cuenta de la tienda de {cliente.nombre}', {})
    messages.success(request, 'Acceso a la tienda reactivado.' if cuenta.activa else
                     'Acceso a la tienda desactivado: el cliente ya no puede ingresar.')
    return _volver_a(request, empresa, cliente)


def _numero_entero(texto, maximo=10 ** 9):
    """Entero positivo escrito en ASCII (sin signo ni letras) o None. Evita desbordes y entradas raras."""
    texto = (texto or '').strip()
    if texto.isascii() and texto.isdecimal() and len(texto) <= 12 and 0 < int(texto) <= maximo:
        return int(texto)
    return None


def _datos_cupon_manual(request, empresa):
    """(argumentos para `emitir`, None) o (None, mensaje de error) a partir del formulario de la ficha."""
    from decimal import Decimal, InvalidOperation
    post = request.POST
    tipo = post.get('tipo', '')
    dias = (post.get('dias') or '30').strip()
    if not (dias.isascii() and dias.isdecimal()):
        return None, 'La vigencia debe ser un número de días.'
    datos = {'tipo': tipo, 'descripcion': post.get('descripcion', ''), 'dias': int(dias) if len(dias) < 9 else 10 ** 9}
    if tipo == 'productos':
        cantidad = _numero_entero(post.get('cantidad') or '1', 10000)
        if cantidad is None:
            return None, 'La cantidad debe ser un número.'
        ids = {_numero_entero(i) for i in post.getlist('productos')}
        encontrados = list(Producto.objects.filter(empresa=empresa, pk__in=ids - {None}).order_by('pk'))
        if None in ids or len(encontrados) != len(ids):
            return None, 'Alguno de los productos ya no está en tu catálogo. Actualiza la página e inténtalo de nuevo.'
        datos['productos'] = [(p, cantidad) for p in encontrados]
    elif tipo in ('descuento_fijo', 'descuento_pct'):
        try:
            valor = Decimal((post.get('valor') or '').strip().replace(',', '.'))
        except InvalidOperation:
            valor = None
        if valor is None or not valor.is_finite():
            return None, 'El valor del descuento debe ser un número.'
        datos['valor'] = valor
    return datos, None


@login_required
@requiere_modulo('clientes', accion='editar')
@require_POST
def otorgar_cupon(request, cliente_id):
    """Referidos R0b (S9): el negocio le otorga un cupón manual a un cliente de SU empresa que tiene cuenta en la tienda."""
    from clientes.cuentas import normalizar_cedula
    from clientes.models import CuentaCliente
    from cupones.servicio import CuponError, emitir
    from ventas.auditoria import auditar

    empresa = request.empresa
    cliente = get_object_or_404(clientes_de_empresa(empresa), pk=cliente_id)
    volver = redirect('detalle_cliente', cliente_id=cliente.pk)
    cuenta = CuentaCliente.objects.filter(empresa=empresa, cedula=normalizar_cedula(cliente.ruc_cedula)).first()
    if cuenta is None:
        messages.warning(request, 'Este cliente aún no tiene cuenta en la tienda. Dale acceso primero.')
        return volver
    datos, error = _datos_cupon_manual(request, empresa)
    if error is None:
        try:
            cupon, _ = emitir(empresa, cuenta, origen='manual', creado_por=request.user, **datos)
        except CuponError as e:
            error = str(e)
    if error:
        messages.error(request, error)
        return volver
    auditar(empresa, request.user, 'cupon_otorgado', cupon, f'Cupón manual para {cliente.nombre}',
            {'tipo': cupon.tipo, 'valor': str(cupon.valor)})  # nunca el token ni el código
    messages.success(request, f'Cupón otorgado a {cliente.nombre}. '
                              f'Vence el {timezone.localtime(cupon.vence_en):%d/%m/%Y}.')
    return volver


@login_required
@requiere_modulo('clientes', accion='editar')
@require_POST
def anular_cupon(request, cliente_id, cupon_id):
    """Referidos R0b: anula un cupón disponible de este cliente (de la empresa del usuario)."""
    from cupones.servicio import CuponError, anular

    empresa = request.empresa
    cliente = get_object_or_404(clientes_de_empresa(empresa), pk=cliente_id)
    try:
        from clientes.cuentas import normalizar_cedula
        from clientes.models import CuentaCliente
        cuenta = CuentaCliente.objects.filter(empresa=empresa, cedula=normalizar_cedula(cliente.ruc_cedula)).first()
        if cuenta is None:
            raise CuponError('No encontramos ese cupón en esta tienda.')
        # Solo un cupón de ESTE cliente: la auditoría y la ficha apuntan al dueño real del cupón.
        anular(empresa, cupon_id, request.POST.get('motivo', ''), request.user, cuenta=cuenta)
    except CuponError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, 'Cupón anulado.')
    return redirect('detalle_cliente', cliente_id=cliente.pk)
