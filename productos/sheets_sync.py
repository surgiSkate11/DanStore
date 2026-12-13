import json
import os
import re
import uuid
import logging
from collections import defaultdict
from decimal import Decimal

import gspread
from decouple import config
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials as OAuthCredentials

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import models
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.utils import timezone

from clientes.models import Cliente
from empresas.mixins import requiere_modulo
from productos.models import Producto, TipoProducto
from ventas.models import Venta, DetalleVenta

logger = logging.getLogger(__name__)

# Permitir OAuth sobre HTTP solo en desarrollo local: en producción el token
# viajaría sin cifrar.
if settings.DEBUG:
    os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'


def limpiar_precio(valor):
    """
    Limpia el formato de precio: $3.50 → 3.50
    """
    if not valor:
        return None
    
    # Si ya es número, devolverlo
    if isinstance(valor, (int, float)):
        return valor
    
    # Si es string, limpiar símbolos
    if isinstance(valor, str):
        # Eliminar $, espacios, comas
        valor_limpio = re.sub(r'[$,\s]', '', valor.strip())
        try:
            return float(valor_limpio)
        except ValueError:
            return None
    
    return None


def obtener_oauth_client_config():
    """
    Arma la configuración del cliente OAuth de Google para el flujo de
    Sheets. Prioriza las variables de entorno GOOGLE_OAUTH_CLIENT_ID /
    GOOGLE_OAUTH_CLIENT_SECRET (necesario en Render: el disco es efímero,
    así que client_secrets.json no sobrevive a un redeploy). Si esas
    variables no están seteadas, cae al archivo client_secrets.json local
    — así tu entorno de desarrollo sigue funcionando exactamente igual
    que hasta ahora, sin que tengas que cambiar nada ahí.

    Devuelve un dict con la misma forma que tiene client_secrets.json,
    listo para pasarle a Flow.from_client_config().
    """
    client_id = config('GOOGLE_OAUTH_CLIENT_ID', default=None)
    client_secret = config('GOOGLE_OAUTH_CLIENT_SECRET', default=None)

    if client_id and client_secret:
        return {
            'web': {
                'client_id': client_id,
                'client_secret': client_secret,
                'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
                'token_uri': 'https://oauth2.googleapis.com/token',
                'auth_provider_x509_cert_url': 'https://www.googleapis.com/oauth2/v1/certs',
            }
        }

    # Fallback: archivo local (solo para desarrollo)
    client_secrets_file = os.path.join(settings.BASE_DIR, 'client_secrets.json')
    if os.path.exists(client_secrets_file):
        with open(client_secrets_file, 'r') as f:
            return json.load(f)

    return None


def conectar_google_sheets(empresa=None):
    """Conecta con Google Sheets usando OAuth 2.0 por empresa (Empresa.google_oauth_credentials, cifrado)"""
    try:
        if not empresa:
            return None, "Error interno: Empresa no especificada para la conexión."

        if not empresa.google_oauth_credentials:
            return None, "No has iniciado sesión en Google Sheets. Por favor, conecta tu cuenta."

        creds_data = json.loads(empresa.google_oauth_credentials)

        creds = OAuthCredentials(
            token=creds_data['token'],
            refresh_token=creds_data['refresh_token'],
            token_uri=creds_data['token_uri'],
            client_id=creds_data['client_id'],
            client_secret=creds_data['client_secret'],
            scopes=creds_data['scopes']
        )

        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            # Guardar el token renovado, cifrado, en la base de datos
            creds_data['token'] = creds.token
            empresa.google_oauth_credentials = json.dumps(creds_data)
            empresa.save(update_fields=['google_oauth_credentials'])

        client = gspread.authorize(creds)
        return client, None
    except Exception as e:
        logger.exception('Error de conexión OAuth con Google Sheets (empresa %s)', getattr(empresa, 'id', None))
        return None, "Error de conexión OAuth: La sesión puede haber expirado. Vuelve a conectar tu cuenta."


@login_required
@requiere_modulo('productos', accion='crear')
def sincronizar_sheets(request):
    """Vista para sincronizar productos desde Google Sheets"""
    if not getattr(request, 'empresa', None):
        messages.error(request, "Tu usuario no tiene una empresa asociada o la cuenta está suspendida.")
        return redirect('home')

    scopes = ['https://www.googleapis.com/auth/spreadsheets', 'https://www.googleapis.com/auth/drive']
    client_config = obtener_oauth_client_config()

    # ── 1. CALLBACK OAUTH: El usuario regresa de Google con el token ──
    if 'code' in request.GET:
        try:
            state = request.session.get('oauth_state')
            flow = Flow.from_client_config(
                client_config,
                scopes=scopes,
                state=state,
                redirect_uri=request.build_absolute_uri(request.path)
            )
            flow.fetch_token(authorization_response=request.build_absolute_uri())
            credentials = flow.credentials
            
            creds_data = {
                'token': credentials.token,
                'refresh_token': credentials.refresh_token,
                'token_uri': credentials.token_uri,
                'client_id': credentials.client_id,
                'client_secret': credentials.client_secret,
                'scopes': credentials.scopes
            }
            request.empresa.google_oauth_credentials = json.dumps(creds_data)
            request.empresa.save(update_fields=['google_oauth_credentials'])

            messages.success(request, '✅ ¡Cuenta de Google conectada exitosamente!')
            return redirect('sincronizar_sheets')
        except Exception as e:
            logger.exception('Error en callback OAuth de Google Sheets. Usuario: %s', request.user.id)
            messages.error(request, 'No se pudo completar la conexión con Google. Intenta iniciar sesión nuevamente.')
            return redirect('sincronizar_sheets')

    # ── 2. INICIAR LOGIN OAUTH ──
    if request.GET.get('action') == 'login':
        if not client_config:
            messages.error(request, 'Falta configurar las credenciales de Google en el servidor. Contacta a soporte.')
            return redirect('sincronizar_sheets')

        flow = Flow.from_client_config(
            client_config,
            scopes=scopes,
            redirect_uri=request.build_absolute_uri(request.path)
        )
        authorization_url, state = flow.authorization_url(
            access_type='offline',
            include_granted_scopes='true',
            prompt='consent' # Fuerza la emisión de refresh_token
        )
        request.session['oauth_state'] = state
        return redirect(authorization_url)
        
    # ── 3. DESCONECTAR CUENTA ──
    if request.GET.get('action') == 'logout':
        request.empresa.google_oauth_credentials = ''
        request.empresa.save(update_fields=['google_oauth_credentials'])
        messages.info(request, 'Cuenta de Google desconectada.')
        return redirect('sincronizar_sheets')
    
    if request.method == 'POST':
        sheet_url = request.POST.get('sheet_url', '').strip()
        rango_celdas = request.POST.get('rango_celdas', '').strip()
        
        if not sheet_url:
            messages.error(request, 'Debes proporcionar la URL de Google Sheets')
            return redirect('sincronizar_sheets')
        
        # Conectar con Google Sheets
        client, error = conectar_google_sheets(request.empresa)
        if error:
            messages.error(request, f'{error}')
            return redirect('sincronizar_sheets')
        
        try:
            # Abrir la hoja
            sheet = client.open_by_url(sheet_url)
            worksheet = sheet.get_worksheet(0)  # Primera hoja
            
            # Obtener valores directamente (como lista de listas)
            if rango_celdas:
                valores = worksheet.get(rango_celdas)
            else:
                valores = worksheet.get_all_values()
            
            if not valores or len(valores) < 2:
                messages.error(request, 'No se encontraron datos')
                return redirect('sincronizar_sheets')
            
            productos_creados = 0
            productos_actualizados = 0
            errores = []
            correcciones = []  # estados corregidos según el stock (S8)
            
            # Primera fila = encabezados
            headers = valores[0]
            
            # Buscar índices de columnas por NOMBRE (no por posición)
            # El orden de las columnas puede cambiar, pero los nombres deben existir
            idx_nombre = next((i for i, h in enumerate(headers) if any(k in h.lower() for k in ['nombre', 'producto', 'artículo', 'articulo'])), None)
            idx_tipo = next((i for i, h in enumerate(headers) if 'tipo' in h.lower()), None)
            idx_categoria = next((i for i, h in enumerate(headers) if 'categoria' in h.lower() or 'categoría' in h.lower()), None)
            idx_marca = next((i for i, h in enumerate(headers) if 'marca' in h.lower()), None)
            idx_color = next((i for i, h in enumerate(headers) if 'color' in h.lower()), None)
            idx_talla = next((i for i, h in enumerate(headers) if any(k in h.lower() for k in ['talla', 'variante', 'modelo', 'sabor', 'peso', 'medida', 'versión', 'version'])), None)
            
            # Distinguir entre precio de venta y precio real
            idx_precio = next((i for i, h in enumerate(headers) if 'precio venta' in h.lower()), None)
            if idx_precio is None:
                # Fallback: buscar cualquier columna que tenga "precio" y no diga "real"
                idx_precio = next((i for i, h in enumerate(headers) if 'precio' in h.lower() and 'real' not in h.lower()), None)
                
            idx_observacion = next((i for i, h in enumerate(headers) if 'observación' in h.lower() or 'observacion' in h.lower() or 'descripción' in h.lower() or 'descripcion' in h.lower()), None)
            idx_vendido_a = next((i for i, h in enumerate(headers) if 'vendido' in h.lower() or 'cliente' in h.lower()), None)  # Columna "Vendido a"
            idx_precio_real = next((i for i, h in enumerate(headers) if 'precio real' in h.lower()), None)  # Columna "Precio Real"
            idx_estado = next((i for i, h in enumerate(headers) if 'estado' in h.lower()), None)  # Columna "Estado"
            
            if (idx_nombre is None and idx_tipo is None) or idx_categoria is None or idx_talla is None or idx_precio is None:
                messages.error(request, f'Faltan columnas obligatorias. Tu hoja debe incluir al menos: Nombre (o Tipo), Categoría, Variante (o Talla) y Precio.')
                return redirect('sincronizar_sheets')
            
            # VALIDACIÓN: Verificar si hay productos existentes y advertir sobre columnas faltantes
            productos_existentes_count = Producto.objects.filter(empresa=request.empresa, google_sheets_row__isnull=False).count()
            
            if productos_existentes_count > 0:
                # Si ya hay productos sincronizados, validar que no falten columnas importantes
                columnas_faltantes = []
                if idx_estado is None:
                    columnas_faltantes.append('Estado')
                if idx_vendido_a is None:
                    columnas_faltantes.append('Vendido A')
                if idx_precio_real is None:
                    columnas_faltantes.append('Precio Real')
                
                if columnas_faltantes:
                    messages.warning(request, f'Columnas no encontradas: {", ".join(columnas_faltantes)}. Verifica que los nombres de las columnas sean correctos. Esto puede causar pérdida de información.')
                    # Preguntar al usuario si desea continuar
                    if not request.POST.get('confirmar_sin_columnas'):
                        messages.error(request, f'Sincronización cancelada. Tienes {productos_existentes_count} productos sincronizados que podrían perder información si continúas sin las columnas: {", ".join(columnas_faltantes)}')
                        return redirect('sincronizar_sheets')
            
            # OPTIMIZACIÓN: Obtener todos los productos existentes de una sola vez
            productos_existentes = {p.google_sheets_row: p for p in Producto.objects.filter(empresa=request.empresa, google_sheets_row__isnull=False).select_related('tipo_producto')}
            
            # OPTIMIZACIÓN: Obtener o crear todos los tipos de producto de una vez
            tipos_producto_cache = {tp.nombre: tp for tp in TipoProducto.objects.filter(empresa=request.empresa)}
            tipos_producto_nuevos = set()
            
            # Listas para bulk operations
            productos_a_crear = []
            productos_a_actualizar = []
            
            for idx, fila in enumerate(valores[1:], start=2):  # Empezar desde fila 2
                try:
                    # Obtener valores usando los índices encontrados
                    nombre_prod = str(fila[idx_nombre]).strip() if idx_nombre is not None and len(fila) > idx_nombre and fila[idx_nombre] else ''
                    tipo_str = str(fila[idx_tipo]).strip() if len(fila) > idx_tipo and fila[idx_tipo] else ''
                    categoria_str = str(fila[idx_categoria]).strip() if len(fila) > idx_categoria and fila[idx_categoria] else ''
                    marca = str(fila[idx_marca]).strip() if idx_marca is not None and len(fila) > idx_marca and fila[idx_marca] else ''
                    color = str(fila[idx_color]).strip() if idx_color is not None and len(fila) > idx_color and fila[idx_color] else ''
                    talla = str(fila[idx_talla]).strip() if len(fila) > idx_talla and fila[idx_talla] else ''
                    precio_venta = limpiar_precio(fila[idx_precio]) if len(fila) > idx_precio else None
                    observacion = str(fila[idx_observacion]).strip() if idx_observacion is not None and len(fila) > idx_observacion and fila[idx_observacion] else ''
                    vendido_a = str(fila[idx_vendido_a]).strip() if idx_vendido_a is not None and len(fila) > idx_vendido_a and fila[idx_vendido_a] else ''
                    precio_real = limpiar_precio(fila[idx_precio_real]) if idx_precio_real is not None and len(fila) > idx_precio_real else None
                    estado_sheets = str(fila[idx_estado]).strip().lower() if idx_estado is not None and len(fila) > idx_estado and fila[idx_estado] else ''
                    
                    # Inteligencia: Si no hay "nombre" pero hay "tipo", usamos tipo como nombre
                    if not nombre_prod and tipo_str:
                        nombre_prod = tipo_str
                    elif not tipo_str and nombre_prod:
                        tipo_str = "General"
                        
                    # Validar SOLO campos obligatorios: Nombre, Categoría, Variante, Precio
                    if not nombre_prod or not categoria_str or not talla or not precio_venta:
                        errores.append(f"Fila {idx}: Faltan datos obligatorios (Nombre: '{nombre_prod}', Categoría: '{categoria_str}', Variante: '{talla}', Precio: '{precio_venta}')")
                        continue
                    
                    # OPTIMIZACIÓN: Obtener o crear tipo de producto usando cache
                    if tipo_str not in tipos_producto_cache:
                        if tipo_str not in tipos_producto_nuevos:
                            tipo_producto = TipoProducto.objects.create(nombre=tipo_str, empresa=request.empresa)
                            tipos_producto_cache[tipo_str] = tipo_producto
                            tipos_producto_nuevos.add(tipo_str)
                    tipo_producto = tipos_producto_cache[tipo_str]
                    

                    # Guardar la categoría exactamente como viene del Sheets
                    categoria_nueva = categoria_str.strip()

                    # Rango de edad es el mismo valor de talla
                    variante_nueva = talla
                    
                    # Determinar estado desde la columna "Estado" del Sheet
                    # Mapeo inteligente con sinónimos
                    mapeo_estado = {
                        'disponible': 'disponible', 'stock': 'disponible', 'libre': 'disponible',
                        'reservado': 'reservado', 'separado': 'reservado', 'apartado': 'reservado', 'pendiente': 'reservado',
                        'vendido': 'vendido', 'vendida': 'vendido', 'pagado': 'vendido', 'entregado': 'vendido'
                    }
                    
                    estado = 'disponible' # Default
                    for clave, valor_oficial in mapeo_estado.items():
                        if estado_sheets and clave in estado_sheets:
                            estado = valor_oficial
                            break
                            
                    # Si está completamente vacío pero tiene cliente, lo forzamos a vendido
                    if not estado_sheets and vendido_a:
                        estado = 'vendido'
                    
                    # Buscar si ya existe producto con este número de fila
                    producto_existente = productos_existentes.get(idx)

                    # La hoja no trae stock, así que manda su estado y el stock se ajusta
                    # a la regla única de Producto (L21): vendido -> 0, disponible con 0 -> 1.
                    stock_actual = producto_existente.stock if producto_existente else None
                    stock_nuevo = Producto.stock_segun_estado(estado, stock_actual)
                    if producto_existente and stock_nuevo != stock_actual:
                        correcciones.append(
                            f"Fila {idx}: '{nombre_prod}' está {estado} en la hoja; "
                            f"su stock pasó de {stock_actual} a {stock_nuevo}"
                        )

                    # Generar descripción automática
                    descripcion_partes = []
                    if marca:
                        descripcion_partes.append(f"Marca: {marca}")
                    if color:
                        descripcion_partes.append(f"Color: {color}")
                    if observacion:
                        descripcion_partes.append(observacion)
                    descripcion = " | ".join(descripcion_partes)
                    
                    if producto_existente:
                        # OPTIMIZACIÓN: Solo actualizar si hay cambios reales
                        cambios_detectados = (
                            producto_existente.tipo_producto != tipo_producto or
                            producto_existente.marca != marca or
                            producto_existente.color != color or
                            producto_existente.categoria != categoria_nueva or
                            producto_existente.variante != variante_nueva or
                            producto_existente.precio != precio_venta or
                            producto_existente.precio_real != precio_real or
                            producto_existente.descripcion != descripcion or
                            producto_existente.vendido_a != vendido_a or
                            producto_existente.estado != estado or
                            producto_existente.stock != stock_nuevo or
                            producto_existente.origen != 'sheets'
                        )
                        
                        if cambios_detectados:
                            # IMPORTANTE: Si el producto cambió de 'vendido' a otro estado,
                            # eliminar las ventas/facturas asociadas
                            if producto_existente.estado == 'vendido' and estado != 'vendido':
                                # Buscar detalles de venta asociados a este producto
                                # Lote 3c (S5): solo facturas creadas por la sincronización; las del sistema se anulan.
                                detalles = DetalleVenta.objects.filter(
                                    venta__origen='sheets',
                                    producto=producto_existente,
                                    venta__empresa=request.empresa,
                                )
                                
                                # Obtener las ventas asociadas antes de eliminar los detalles
                                ventas_ids = list(detalles.values_list('venta_id', flat=True).distinct())
                                
                                # Eliminar los detalles
                                detalles.delete()
                                
                                # Eliminar ventas que quedaron sin productos
                                for venta_id in ventas_ids:
                                    try:
                                        venta = Venta.objects.get(
                                            id=venta_id,
                                            empresa=request.empresa,
                                        )
                                        # Si la venta ya no tiene productos, eliminarla
                                        if not venta.detalles.exists():
                                            venta.delete()
                                        else:
                                            # Si aún tiene productos, recalcular totales
                                            venta.calcular_total()
                                    except Venta.DoesNotExist:
                                        pass
                            
                            # Actualizar solo si hubo cambios
                            producto_existente.nombre = nombre_prod
                            producto_existente.tipo_producto = tipo_producto
                            producto_existente.marca = marca
                            producto_existente.color = color
                            producto_existente.categoria = categoria_nueva
                            producto_existente.variante = variante_nueva
                            producto_existente.precio = precio_venta
                            producto_existente.precio_real = precio_real
                            producto_existente.descripcion = descripcion
                            producto_existente.vendido_a = vendido_a
                            producto_existente.estado = estado
                            producto_existente.stock = stock_nuevo
                            producto_existente.origen = 'sheets'
                            productos_a_actualizar.append(producto_existente)
                    else:
                        # Preparar producto nuevo para bulk_create
                        productos_a_crear.append(
                            Producto(
                                empresa=request.empresa,
                                nombre=nombre_prod,
                                tipo_producto=tipo_producto,
                                marca=marca,
                                color=color,
                                categoria=categoria_nueva,
                                variante=variante_nueva,
                                precio=precio_venta,
                                precio_real=precio_real,
                                descripcion=descripcion,
                                vendido_a=vendido_a,
                                estado=estado,
                                stock=stock_nuevo,
                                google_sheets_row=idx,
                                origen='sheets',
                            )
                        )
                except Exception as e:
                    errores.append(f"Fila {idx}: no se pudo procesar — revisa que los datos tengan el formato correcto.")
                    logger.info('Error procesando fila %s en sincronización de Sheets (empresa %s): %s', idx, request.empresa.id, e)
            
            # OPTIMIZACIÓN: Ejecutar bulk operations (solo 2 queries en total)
            if productos_a_crear:
                for producto in productos_a_crear:
                    producto.actualizar_texto_busqueda()
                Producto.objects.bulk_create(productos_a_crear, batch_size=500)
                productos_creados = len(productos_a_crear)
            
            if productos_a_actualizar:
                for producto in productos_a_actualizar:
                    producto.actualizar_texto_busqueda()
                Producto.objects.bulk_update(
                    productos_a_actualizar,
                    ['nombre', 'tipo_producto', 'marca', 'color', 'categoria', 'variante', 'stock',
                     'precio', 'precio_real', 'descripcion', 'vendido_a', 'estado',
                     'origen', 'texto_busqueda'],
                    batch_size=500
                )
                productos_actualizados = len(productos_a_actualizar)
            
            # Guardar configuración de Sheets para sincronización bidireccional
            request.empresa.google_sheets_config = {
                'sheet_url': sheet_url,
                'rango_celdas': rango_celdas,
                'ultima_sincronizacion': str(timezone.now())
            }
            request.empresa.save(update_fields=['google_sheets_config'])
            
            # ========================================
            # MENSAJES DE RESULTADO DE PRODUCTOS
            # ========================================
            # Mostrar PRIMERO los resultados de sincronización de productos
            if productos_creados > 0 and productos_actualizados > 0:
                messages.success(request, f'Sincronización completada: {productos_creados} productos nuevos creados y {productos_actualizados} actualizados')
            elif productos_creados > 0:
                messages.success(request, f'{productos_creados} producto(s) nuevo(s) creado(s) correctamente')
            elif productos_actualizados > 0:
                messages.success(request, f'{productos_actualizados} producto(s) actualizado(s) correctamente')
            else:
                # No hubo cambios
                messages.info(request, 'Sincronización completada. Todos los productos ya están actualizados')
            
            if errores:
                for error in errores[:10]:  # Mostrar primeros 10 errores directamente
                    messages.warning(request, f'{error}')

            if correcciones:
                detalle = ' | '.join(correcciones[:10])
                resto = f' (y {len(correcciones) - 10} más)' if len(correcciones) > 10 else ''
                messages.warning(
                    request,
                    f'Se ajustó el stock de {len(correcciones)} producto(s) según su estado en la hoja: {detalle}{resto}'
                )
            
            # ========================================
            # LIMPIEZA DE CONSISTENCIA - PASO 1
            # ========================================
            # IMPORTANTE: Primero limpiar facturas inconsistentes ANTES de crear nuevas
            # Esto evita que se vuelvan a facturar productos que cambiaron de estado (ej: cancelaron compra)
            
            # Buscar productos en estado 'reservado' o 'disponible' que tengan facturas
            productos_no_vendidos = Producto.objects.filter(
                empresa=request.empresa,
                estado__in=['reservado', 'disponible']
            ).values_list('id', flat=True)
            
            # Buscar detalles de venta de estos productos
            detalles_inconsistentes = DetalleVenta.objects.filter(
                venta__origen='sheets',  # Lote 3c (S5): las facturas del sistema no se borran
                producto_id__in=productos_no_vendidos,
                venta__empresa=request.empresa,
            )
            
            if detalles_inconsistentes.exists():
                # Obtener ventas asociadas antes de eliminar
                ventas_ids = list(detalles_inconsistentes.values_list('venta_id', flat=True).distinct())
                cantidad_detalles = detalles_inconsistentes.count()
                
                # Eliminar detalles inconsistentes
                detalles_inconsistentes.delete()
                
                # Limpiar ventas huérfanas o recalcular totales
                ventas_eliminadas = 0
                ventas_actualizadas = 0
                for venta_id in ventas_ids:
                    try:
                        venta = Venta.objects.get(
                            id=venta_id,
                            empresa=request.empresa,
                        )
                        if not venta.detalles.exists():
                            # Si la venta quedó sin productos, eliminarla
                            venta.delete()
                            ventas_eliminadas += 1
                        else:
                            # Si aún tiene productos, recalcular total
                            venta.calcular_total()
                            ventas_actualizadas += 1
                    except Venta.DoesNotExist:
                        pass
                
                # Mostrar mensaje de limpieza
                if ventas_eliminadas > 0:
                    messages.info(request, f'Limpieza: {ventas_eliminadas} factura(s) eliminada(s) porque los productos cambiaron a estado "reservado" o "disponible"')
                if ventas_actualizadas > 0:
                    messages.info(request, f'Limpieza: {ventas_actualizadas} factura(s) actualizada(s) después de eliminar {cantidad_detalles} producto(s) no vendido(s)')
            
            # ========================================
            # SINCRONIZACIÓN AUTOMÁTICA DE FACTURAS
            # ========================================
            # Después de sincronizar productos Y limpiar facturas inconsistentes,
            # crear facturas automáticamente para productos vendidos (con vendido_a)
            estadisticas_ventas = sincronizar_ventas_desde_sheets(request.empresa)
            
            # Mostrar resultados de sincronización de facturas SOLO si hay actividad
            if estadisticas_ventas['ventas_creadas'] > 0:
                messages.success(request, f"Facturas: {estadisticas_ventas['ventas_creadas']} factura(s) creada(s) automáticamente con {estadisticas_ventas['productos_nuevos']} producto(s)")
            
            if estadisticas_ventas['clientes_creados'] > 0:
                messages.warning(request, f"⚠️ Se registraron {estadisticas_ventas['clientes_creados']} cliente(s) nuevo(s) solo con el nombre desde Sheets. Por favor, edítalos luego para completar su Cédula/RUC.")
            
            # Solo mostrar errores REALES como warning
            if estadisticas_ventas['errores']:
                for error in estadisticas_ventas['errores'][:3]:  # Mostrar primeros 3 errores
                    messages.warning(request, f"Facturas: {error}")
            
            # Nota: NO mostrar mensaje "No hay productos nuevos para facturar" 
            # cuando solo se están actualizando productos existentes
            
        except Exception as e:
            logger.exception('Error inesperado en sincronización de Sheets (empresa %s, usuario %s)', getattr(request.empresa, 'id', None), request.user.id)
            messages.error(request, 'Hubo un problema procesando los datos. Comprueba que tu hoja no tenga celdas combinadas o datos inválidos, e intenta nuevamente.')
        
        return redirect('sincronizar_sheets')
    
    # GET: Mostrar formulario
    total_productos = Producto.objects.filter(empresa=request.empresa, origen='sheets').count()
    
    # Filtramos solo los clientes que provienen de la sincronización de Google Sheets
    total_clientes = Cliente.objects.filter(
        empresas=request.empresa, notas__icontains='Google Sheets'
    ).count()
    valor_total = Producto.objects.filter(
        empresa=request.empresa, origen='sheets'
    ).aggregate(total=Sum('precio'))['total'] or 0
    
    context = {
        'total_productos': total_productos,
        'total_clientes': total_clientes,
        'valor_total': valor_total,
        'tiene_credentials': bool(request.empresa.google_oauth_credentials),
    }
    
    return render(request, 'productos/sincronizar_sheets.html', context)


def determinar_categoria(tipo_str, talla, observacion=''):
    """Determina la categoría según tipo, talla y observación"""
    tipo_lower = tipo_str.lower()
    talla_lower = str(talla).lower()
    obs_lower = observacion.lower()
    
    # Buscar palabras clave
    if 'bebé' in obs_lower or 'bebe' in obs_lower or 'meses' in talla_lower:
        return 'bebe'
    elif 'niño' in obs_lower or 'niña' in obs_lower or any(f'{i} año' in obs_lower for i in range(1, 12)):
        if 'niña' in obs_lower:
            return 'nina'
        return 'nino'
    elif 'joven' in obs_lower or 'adolescente' in obs_lower or any(str(i) in talla_lower for i in range(12, 18)):
        return 'joven'
    elif 'mujer' in obs_lower or 'dama' in obs_lower:
        return 'adulto_mujer'
    elif 'hombre' in obs_lower or 'caballero' in obs_lower:
        return 'adulto_hombre'
    else:
        # Por defecto según talla
        if talla_lower in ['xs', 's', 'm', 'l', 'xl', 'xxl', 'xxxl']:
            return 'adulto_mujer'  # Por defecto
        return 'adulto_hombre'


def mapear_talla(talla, categoria):
    """Mapea la talla según la categoría"""
    talla_str = str(talla).strip()
    
    if categoria == 'bebe':
        # Buscar patrones de meses
        if '0-3' in talla_str or '0_3' in talla_str:
            return '0-3'
        elif '3-6' in talla_str or '3_6' in talla_str:
            return '3-6'
        elif '6-9' in talla_str or '6_9' in talla_str:
            return '6-9'
        elif '9-12' in talla_str or '9_12' in talla_str:
            return '9-12'
    
    elif categoria in ['nino', 'nina']:
        # Buscar número de años (1-11)
        for i in range(1, 12):
            if str(i) in talla_str:
                return str(i)
    
    elif categoria == 'joven':
        # Buscar número de años (12-17)
        for i in range(12, 18):
            if str(i) in talla_str:
                return str(i)
    
    elif categoria in ['adulto_hombre', 'adulto_mujer']:
        # Tallas estándar
        talla_upper = talla_str.upper()
        tallas_validas = ['XS', 'S', 'M', 'L', 'XL', 'XXL', 'XXXL']
        for talla_valida in tallas_validas:
            if talla_valida in talla_upper:
                return talla_valida
    
    return talla_str  # Devolver como está si no se puede mapear


@login_required
@requiere_modulo('productos', accion='editar')
def subir_fotos_productos(request):
    """Vista para subir fotos a productos sincronizados desde Sheets"""
    if not getattr(request, 'empresa', None):
        messages.error(request, "Tu usuario no tiene una empresa asociada.")
        return redirect('home')
    
    if request.method == 'POST':
        producto_id = request.POST.get('producto_id')
        imagen = request.FILES.get('imagen')
        
        if producto_id and imagen:
            try:
                producto = Producto.objects.get(id=producto_id, origen='sheets', empresa=request.empresa)
                producto.imagen = imagen
                producto.save()
                messages.success(request, f'Foto subida para el producto')
            except Producto.DoesNotExist:
                messages.error(request, 'Producto no encontrado')
        
        return redirect('subir_fotos_productos')
    
    # GET: Listar productos sin foto (campo vacío o NULL) - Limitar a 100 más recientes
    productos_sin_foto = Producto.objects.select_related('tipo_producto').filter(
        empresa=request.empresa,
        origen='sheets'
    ).filter(
        models.Q(imagen='') | models.Q(imagen__isnull=True)
    ).exclude(estado='vendido').order_by('-creado_en')[:100]
    
    context = {
        'productos': productos_sin_foto,
    }
    
    return render(request, 'productos/subir_fotos.html', context)


def agregar_cliente_a_sheets(nombre_cliente, sheet_url=None, empresa=None):
    """
    Agrega un nuevo cliente al Google Sheets en la columna de validación de datos.
    Esto permite que aparezca en el dropdown del campo 'vendido_a' en futuros productos.
    
    Args:
        nombre_cliente: Nombre del cliente a agregar
        sheet_url: URL del Google Sheet (opcional, se puede guardar en settings)
    
    Returns:
        tuple: (success: bool, message: str)
    """
    try:
        # Conectar con Google Sheets (ahora con permisos de escritura)
        client, error = conectar_google_sheets(empresa)
        if error:
            return False, f"Error de conexión: {error}"
        
        # Sin URL explícita se usa la hoja guardada en la propia empresa, nunca otra.
        if not sheet_url and empresa is not None:
            sheet_url = (empresa.google_sheets_config or {}).get('sheet_url')
        if not sheet_url:
            return False, "No se ha configurado la URL del Google Sheet"
        
        # Abrir el Google Sheet
        sheet = client.open_by_url(sheet_url)
        worksheet = sheet.get_worksheet(0)  # Primera hoja
        
        # Buscar la columna "vendido_a" o "Cliente" en los encabezados
        headers = worksheet.row_values(1)
        
        # Encontrar la columna de clientes
        columna_cliente = None
        for idx, header in enumerate(headers):
            if header.lower() in ['vendido_a', 'cliente', 'vendido a']:
                columna_cliente = idx + 1  # gspread usa índice basado en 1
                break
        
        if not columna_cliente:
            return False, "No se encontró la columna de clientes en el Google Sheet"
        
        # Obtener todos los valores de la columna de clientes (sin header)
        letra_columna = chr(64 + columna_cliente)  # Convertir número a letra (1=A, 2=B, etc.)
        clientes_existentes = worksheet.col_values(columna_cliente)[1:]  # Excluir header
        
        # Verificar si el cliente ya existe
        if nombre_cliente in clientes_existentes:
            return True, f"Cliente '{nombre_cliente}' ya existe en Google Sheets"
        
        # Agregar el nuevo cliente al final de la columna
        # Buscar la primera celda vacía en la columna
        fila_nueva = len([c for c in clientes_existentes if c.strip()]) + 2  # +2 por header y índice base-1
        
        # Agregar el cliente
        worksheet.update_cell(fila_nueva, columna_cliente, nombre_cliente)
        
        return True, f"✅ Cliente '{nombre_cliente}' agregado exitosamente al Google Sheet"
        
    except Exception as e:
        logger.exception('Error al agregar cliente "%s" a Google Sheets (empresa %s)', nombre_cliente, getattr(empresa, 'id', None))
        return False, "No se pudo agregar el cliente a Google Sheets. Intenta nuevamente."



def sincronizar_ventas_desde_sheets(empresa):
    """
    Sincroniza ventas desde Google Sheets.
    SOLO crea facturas para productos que NO estén ya facturados.
    Esto permite que cada sincronización cree facturas nuevas solo con compras nuevas.
    
    Returns:
        dict: Estadísticas de sincronización (ventas_creadas, productos_nuevos, errores)
    """
    estadisticas = {
        'ventas_creadas': 0,
        'productos_nuevos': 0,
        'productos_ya_facturados': 0,
        'clientes_creados': 0,
        'mensaje_info': None,
        'errores': []
    }
    
    try:
        # OPTIMIZACIÓN: Obtener productos con estado 'vendido' que NO estén ya en una factura
        # Usar set() para búsqueda O(1) en lugar de lista
        productos_ya_facturados_ids = set(DetalleVenta.objects.filter(venta__empresa=empresa).values_list('producto_id', flat=True))
        
        # OPTIMIZACIÓN: select_related evita N+1 queries, only() reduce campos cargados
        productos_nuevos = Producto.objects.filter(
            empresa=empresa,
            estado='vendido',  # SOLO productos con estado vendido
            vendido_a__isnull=False
        ).exclude(
            vendido_a=''
        ).exclude(
            id__in=productos_ya_facturados_ids
        ).select_related('tipo_producto').only(
            'id', 'vendido_a', 'precio', 'precio_real', 'tipo_producto__nombre'
        )
        
        if not productos_nuevos.exists():
            estadisticas['mensaje_info'] = 'No hay productos nuevos para facturar. Todos los productos vendidos ya tienen factura.'
            return estadisticas
        
        # Contar productos ya facturados para estadísticas
        productos_vendidos_total = Producto.objects.filter(
            empresa=empresa,
            vendido_a__isnull=False
        ).exclude(vendido_a='').count()
        estadisticas['productos_ya_facturados'] = productos_vendidos_total - productos_nuevos.count()
        estadisticas['productos_nuevos'] = productos_nuevos.count()
        
        # Agrupar productos NUEVOS por cliente
        ventas_por_cliente = defaultdict(list)
        
        for producto in productos_nuevos:
            cliente_nombre = producto.vendido_a.strip()
            ventas_por_cliente[cliente_nombre].append(producto)
        
        # OPTIMIZACIÓN: Obtener o crear todos los clientes de una vez
        clientes_cache = {}
        nombres_clientes = list(ventas_por_cliente.keys())
        clientes_existentes = Cliente.objects.filter(empresas=empresa, nombre__in=nombres_clientes)
        for cliente in clientes_existentes:
            clientes_cache[cliente.nombre] = cliente
        
        # Crear clientes nuevos en batch
        clientes_nuevos = []
        for nombre in nombres_clientes:
            if nombre not in clientes_cache:
                nuevo_cliente = Cliente(
                    nombre=nombre,
                    ruc_cedula=f"SYS-{uuid.uuid4().hex[:8].upper()}",
                    notas='Cliente incompleto desde Google Sheets. Requiere actualización.'
                )
                clientes_nuevos.append(nuevo_cliente)
        
        if clientes_nuevos:
            Cliente.objects.bulk_create(clientes_nuevos, batch_size=100)
            for nc in clientes_nuevos:
                nc.empresas.add(empresa)
            estadisticas['clientes_creados'] = len(clientes_nuevos)
            # Actualizar cache con clientes nuevos
            for cliente in clientes_nuevos:
                clientes_cache[cliente.nombre] = cliente
        
        # Crear facturas por cada cliente (solo con productos nuevos)
        for cliente_nombre, productos in ventas_por_cliente.items():
            try:
                cliente = clientes_cache[cliente_nombre]
                
                # Crear nueva venta para estos productos (solo se crea cuando hay pago)
                venta = Venta.objects.create(
                    empresa=empresa,
                    cliente=cliente,
                    notas='',
                    origen='sheets',
                    # Los precios del Sheet son finales: la venta nunca recibe IVA, ni al editarla.
                    porcentaje_iva=Decimal('0'),
                )
                
                # Calcular totales y preparar detalles
                subtotal = Decimal('0')
                descuento_total = Decimal('0')
                detalles_a_crear = []
                
                for producto in productos:
                    # Precio oficial/de lista (columna "Precio Venta" del Sheet)
                    precio_venta = producto.precio
                    # Precio realmente pagado (columna "Precio Real" del Sheet)
                    precio_real = producto.precio_real if producto.precio_real else precio_venta
                    
                    # Calcular descuento individual (diferencia entre precio oficial y precio real)
                    if precio_real and precio_real < precio_venta:
                        descuento_individual = precio_venta - precio_real
                        descuento_total += descuento_individual
                    
                    # Preparar detalle para bulk_create
                    detalles_a_crear.append(
                        DetalleVenta(
                            venta=venta,
                            producto=producto,
                            precio_unitario=precio_real
                        )
                    )
                    
                    # Sumar al subtotal (usando precio de venta oficial)
                    subtotal += precio_venta
                
                # OPTIMIZACIÓN: Crear todos los detalles de una vez
                DetalleVenta.objects.bulk_create(detalles_a_crear, batch_size=100)
                
                # Actualizar venta con cálculos
                venta.subtotal = subtotal
                venta.descuento = descuento_total
                venta.total = subtotal - descuento_total + venta.envio + venta.otros_gastos
                venta.save()
                
                estadisticas['ventas_creadas'] += 1
                
            except Exception as e:
                estadisticas['errores'].append(f"No se pudo procesar la factura del cliente {cliente_nombre}. Revisa sus datos e intenta nuevamente.")
                logger.info('Error procesando factura para cliente "%s" (empresa %s): %s', cliente_nombre, empresa.id, e)
                continue
        
    except Exception as e:
        estadisticas['errores'].append("Ocurrió un error inesperado generando las facturas automáticas.")
        logger.exception('Error general en sincronizar_ventas_desde_sheets (empresa %s)', getattr(empresa, 'id', None))
    
    return estadisticas