import csv
import json
import logging
import smtplib
import socket
import ssl
import threading
from decimal import Decimal
from datetime import timedelta

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Avg, Case, Count, DecimalField, ExpressionWrapper, F, Q, Sum, Value, When
from django.db.models.deletion import ProtectedError, RestrictedError
from django.db.models.functions import Coalesce, TruncDate
from django.forms import modelform_factory
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.clickjacking import xframe_options_sameorigin

from clientes.models import Cliente
from empresas.mail_utils import enviar_correo_saas, obtener_config_smtp
from empresas.mixins import requiere_modulo
from clientes.cuentas import cuenta_de_la_sesion
from empresas.models import AjustesTienda, ZonaEnvio
from empresas.modulos import empresa_tiene_modulo, tienda_abierta, modulos_del_plan
from megasistema import visitas as visitas_tienda
from empresas.configuracion_inicial import estado_configuracion
from empresas.models import (
    Empresa, SuscripcionEmpresa, Plan, Ticket, MensajeTicket, ConfiguracionSaaS, ComprobantePagoSuscripcion,
    PagoSuscripcion,
)
from productos.models import Producto
from tiendita_project.subidas import validar_adjunto_ticket
from tiendita_project.utils import form_errors_to_messages, sin_nul
from usuarios.models import ModuloSaaS, RolEmpresa
from usuarios.utils import es_superadmin
from ventas.models import ESTADOS_COBRADOS, ComprobantePago, Venta, DetalleVenta
from ventas.pedidos import porcentaje_iva_tienda

from dashboard import estadisticas as est

logger = logging.getLogger(__name__)

# Identificadores internos de roles de TENANT (Mejor mantenibilidad).
# No hay un ROLE_SUPERADMIN acá: is_superuser es la única fuente de
# verdad para eso — ver usuarios.utils.es_superadmin.
ROLE_OWNER = 'owner'
ROLE_EMPLOYEE = 'employee'

# Períodos (en días) que ofrece el selector de Reportes.
PERIODOS_REPORTE = (7, 30, 90, 365)


DECIMAL_OUTPUT = DecimalField(max_digits=12, decimal_places=2)


def _puede_ver_pedidos(user):
    """Quién ve el tablero de pedidos de hoy: la misma regla de `@requiere_modulo('ventas')` para ver.

    El dueño y el empleado solo si el plan de la empresa incluye 'ventas'. El dueño entonces siempre; un empleado solo si su cargo tiene el módulo 'ventas' y, si el cargo detalla
    permisos de ese módulo, incluye 'ver'. Un cargo antiguo sin detalle pasa (retrocompatibilidad).
    """
    perfil = getattr(user, 'profile', None)
    if perfil is None:
        return False
    if perfil.rol in (ROLE_OWNER, ROLE_EMPLOYEE) and not empresa_tiene_modulo(perfil.empresa, 'ventas'):
        return False  # Lote 3a: el plan de la empresa manda sobre todos los roles
    if perfil.rol == ROLE_OWNER:
        return True
    cargo = perfil.cargo if perfil.rol == ROLE_EMPLOYEE else None
    if cargo is None or not cargo.modulos_permitidos.filter(codigo__iexact='ventas').exists():
        return False
    permisos = cargo.permisos_detallados.get('ventas', None)
    return permisos is None or 'ver' in permisos


def _valor_decimal(cantidad=0):
    return Value(Decimal(str(cantidad)), output_field=DECIMAL_OUTPUT)


def _construir_queryset_rentabilidad(empresa, fecha_inicio):
    """Base de detalles de venta para métricas de rentabilidad y rotación."""
    return (
        DetalleVenta.objects.filter(venta__empresa=empresa, venta__fecha__gte=fecha_inicio)
        .filter(venta__estado__in=ESTADOS_COBRADOS)
        .annotate(fecha_venta=TruncDate('venta__fecha'))
        .annotate(
            utilidad_unitaria=Case(
                When(
                    producto__precio_costo__gt=0,
                    then=ExpressionWrapper(
                        F('precio_unitario') - F('producto__precio_costo'),
                        output_field=DECIMAL_OUTPUT,
                    ),
                ),
                default=Value(None, output_field=DECIMAL_OUTPUT),
                output_field=DECIMAL_OUTPUT,
            ),
            margen_unitario_pct=Case(
                When(
                    producto__precio_costo__gt=0,
                    then=ExpressionWrapper(
                        (F('precio_unitario') - F('producto__precio_costo')) * _valor_decimal(100) / F('producto__precio_costo'),
                        output_field=DECIMAL_OUTPUT,
                    ),
                ),
                default=Value(None, output_field=DECIMAL_OUTPUT),
                output_field=DECIMAL_OUTPUT,
            ),
        )
    )


def _calcular_metricas_rentabilidad(empresa, fecha_inicio, limite=10):
    """Agrupa métricas de utilidad, margen y rotación usando ORM."""
    detalles = _construir_queryset_rentabilidad(empresa, fecha_inicio)

    resumen = detalles.aggregate(
        rentabilidad_promedio=Coalesce(Avg('margen_unitario_pct'), _valor_decimal(0)),
        utilidad_total=Coalesce(Sum('utilidad_unitaria'), _valor_decimal(0)),
        unidades_vendidas=Count('id'),
        ventas_registradas=Count('venta_id', distinct=True),
    )

    top_rentabilidad_qs = (
        detalles.values('producto_id', 'producto__nombre', 'producto__tipo_producto__nombre')
        .annotate(
            margen_promedio=Avg('margen_unitario_pct'),
            utilidad_promedio=Avg('utilidad_unitaria'),
            utilidad_total=Sum('utilidad_unitaria'),
            unidades_vendidas=Count('id'),
        )
        .filter(margen_promedio__isnull=False)
        .order_by('-margen_promedio', '-utilidad_total', '-unidades_vendidas')[:limite]
    )

    rotacion_qs = (
        detalles.values('producto_id', 'producto__nombre', 'producto__tipo_producto__nombre')
        .annotate(
            ventas_count=Count('id'),
            dias_con_venta=Count('fecha_venta', distinct=True),
            utilidad_total=Sum('utilidad_unitaria'),
        )
        .annotate(
            rotacion_score=Case(
                When(
                    dias_con_venta__gt=0,
                    then=ExpressionWrapper(
                        F('ventas_count') * _valor_decimal(1) / F('dias_con_venta'),
                        output_field=DECIMAL_OUTPUT,
                    ),
                ),
                default=_valor_decimal(0),
                output_field=DECIMAL_OUTPUT,
            )
        )
        .filter(ventas_count__gt=0)
        .order_by('-rotacion_score', '-ventas_count', '-utilidad_total')
    )

    rotacion_media = rotacion_qs.aggregate(media=Avg('rotacion_score'))['media'] or Decimal('0')
    alta_rotacion_count = rotacion_qs.filter(rotacion_score__gte=rotacion_media).count()

    producto_mayor_rentabilidad = top_rentabilidad_qs.first()
    top_rotacion = list(rotacion_qs[:limite])

    categorias_rentables = (
        detalles.values('producto__categoria')
        .annotate(
            margen_promedio=Avg('margen_unitario_pct'),
            utilidad_total=Sum('utilidad_unitaria'),
            unidades_vendidas=Count('id'),
        )
        .filter(margen_promedio__isnull=False)
        .order_by('-utilidad_total', '-margen_promedio')[:limite]
    )

    return {
        'resumen': resumen,
        'producto_mayor_rentabilidad': producto_mayor_rentabilidad,
        'alta_rotacion_count': alta_rotacion_count,
        'top_rentabilidad': list(top_rentabilidad_qs),
        'top_rotacion': top_rotacion,
        'categorias_rentables': list(categorias_rentables),
    }


def _serializar_metricas_rentabilidad(metricas):
    """Convierte las metricas ORM a JSON valido para las graficas."""
    return json.dumps(metricas, default=float)


def _obtener_metricas_rentabilidad_seguras(empresa, fecha_inicio):
    """Devuelve metricas o una estructura vacia si el reporte falla."""
    cache_key = f"dashboard:rentabilidad:{empresa.pk}:{fecha_inicio.date().isoformat()}"
    metricas = cache.get(cache_key)
    if metricas is not None:
        return metricas

    try:
        metricas = _calcular_metricas_rentabilidad(empresa, fecha_inicio)
        cache.set(cache_key, metricas, 60)
        return metricas
    except Exception:
        logger.exception("No se pudieron calcular metricas para la empresa %s", empresa.pk)
        return {
            'resumen': {
                'rentabilidad_promedio': 0,
                'utilidad_total': 0,
                'unidades_vendidas': 0,
                'ventas_registradas': 0,
            },
            'producto_mayor_rentabilidad': None,
            'alta_rotacion_count': 0,
            'top_rentabilidad': [],
            'top_rotacion': [],
            'categorias_rentables': [],
        }

def home(request):
    """
    Redirige la ruta principal (/) al nuevo enrutador inteligente de SaaS.
    """
    return redirect('dashboard_router')


@login_required
def dashboard_router(request):
    usuario = request.user
    perfil = getattr(usuario, 'profile', None)
    
    if es_superadmin(usuario):
        return redirect('dashboard_saas')
    elif perfil and perfil.rol == ROLE_OWNER and not perfil.onboarding_completado:
        return redirect('onboarding')
    elif not perfil:
        config = ConfiguracionSaaS.objects.first()
        return render(
            request,
            '403.html',
            status=403,
            context={
                'message': 'Tu cuenta aún no está configurada. Contacta al administrador del sistema.',
                'sin_perfil': True,
                'support_email': config.support_email if config else '',
            },
        )
    elif perfil.rol in [ROLE_OWNER, ROLE_EMPLOYEE]:
        # CORRECCIÓN: antes se redirigía directo a dashboard_tenant sin
        # chequear empresa acá. dashboard_tenant SÍ chequea empresa, pero
        # su fallback es redirect('onboarding') — y onboarding() solo
        # sabe manejar a un 'owner' que todavía NO completó el onboarding.
        # Para un 'employee' sin empresa, o un 'owner' con
        # onboarding_completado=True pero empresa=None (posible desde que
        # el panel de Control de BD permite editar esos campos por
        # separado sin que estén atados entre sí), esto producía un
        # bucle infinito: dashboard_router → dashboard_tenant →
        # onboarding → dashboard_router → ... Ahora se corta acá mismo,
        # antes de llegar a dashboard_tenant.
        if not perfil.empresa:
            config = ConfiguracionSaaS.objects.first()
            return render(
                request,
                '403.html',
                status=403,
                context={
                    'message': 'Tu perfil todavía no tiene una empresa asignada. Contacta al administrador del sistema.',
                    'sin_empresa': True,
                    'support_email': config.support_email if config else '',
                },
            )
        return redirect('dashboard_tenant')
    else:
        if getattr(perfil, 'empresa', None):
            return redirect('tienda_publica', slug=perfil.empresa.slug)
        return redirect('home')


@login_required
def dashboard_saas(request):
    """Dashboard GLOBAL y exclusivo para el dueño del software (SuperAdmin)"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales del sistema.")
        
    # Métricas Globales SaaS
    total_empresas = Empresa.objects.count()
    empresas_activas = Empresa.objects.filter(activa=True).count()
    
    ahora = timezone.now()
    suscripciones = SuscripcionEmpresa.objects.select_related('empresa', 'plan').all()
    # MRR de hoy: solo suscripciones con plan, de empresas activas y no vencidas.
    # Las anuales aportan 1/12 de su precio por mes (misma regla que el historial).
    mrr_estimado = sum(
        (est.mrr_suscripcion(s.plan.precio_mensual, s.plan.precio_anual, s.tipo_plan)
         for s in suscripciones.filter(
             plan__isnull=False, empresa__activa=True, fecha_vencimiento__gte=ahora)),
        Decimal('0'),
    )

    # Historial de MRR (estimado según suscripciones vigentes en cada mes)
    mrr_historico = est.mrr_historico(12)
    valores_mrr = mrr_historico['valores']
    mrr_variacion = est.variacion_pct(valores_mrr[-1], valores_mrr[-2]) if len(valores_mrr) >= 2 else None

    # Distribución real de empresas activas por plan. Sin suscripciones, listas
    # vacías: la plantilla muestra el estado vacío en vez de un dato inventado.
    planes_stats = list(
        Plan.objects.annotate(
            num_suscripciones=Count('suscripciones', filter=Q(suscripciones__empresa__activa=True))
        ).values('nombre', 'num_suscripciones')
    )
    if any(p['num_suscripciones'] for p in planes_stats):
        planes_labels = [p['nombre'] for p in planes_stats]
        planes_series = [p['num_suscripciones'] for p in planes_stats]
    else:
        planes_labels, planes_series = [], []

    context = {
        'total_empresas': total_empresas,
        'empresas_activas': empresas_activas,
        'suscripciones': suscripciones,
        'mrr_estimado': mrr_estimado,
        'mrr_historico': mrr_historico,
        'mrr_variacion': mrr_variacion,
        'planes_labels': planes_labels,
        'planes_series': planes_series,
    }
    return render(request, 'dashboard/saas_dashboard.html', context)


@login_required
def saas_empresas(request):
    """Vista del SuperAdmin para gestionar Inquilinos (Tenants)"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")
        
    empresas = Empresa.objects.select_related('suscripcion').prefetch_related('empleados__user').order_by('-fecha_creacion')
    return render(request, 'dashboard/saas_empresas.html', {'empresas': empresas})


@login_required
def exportar_empresas_csv(request):
    """Exporta el listado de empresas a CSV para el Super Admin"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")
        
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    filename = f'empresas_saas_{timezone.now().strftime("%Y%m%d")}.csv'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    
    response.write(u'\ufeff'.encode('utf8'))  # Forzar codificación UTF-8 para Excel
    writer = csv.writer(response)
    writer.writerow(['ID', 'Nombre de Empresa', 'URL Slug', 'Estado', 'Fecha Registro', 'Teléfono', 'Email de Contacto'])
    
    # Prefetch empleados para sacar el email del dueño de forma eficiente
    empresas = Empresa.objects.prefetch_related('empleados__user').all()
    
    for emp in empresas:
        estado = "Activa" if emp.activa else "Suspendida"
        dueño_perfil = next((p for p in emp.empleados.all() if p.rol == ROLE_OWNER), None)
        email = dueño_perfil.user.email if dueño_perfil and dueño_perfil.user else "Sin email"
        
        writer.writerow([emp.id, emp.nombre, emp.slug, estado, emp.fecha_creacion.strftime("%Y-%m-%d"), emp.telefono_whatsapp, email])
        
    return response


@login_required
def toggle_estado_empresa(request, empresa_id):
    """Suspende o activa una empresa (Tenant)"""
    if not es_superadmin(request.user) or request.method != 'POST':
        raise PermissionDenied("Acción no permitida.")
        
    empresa = get_object_or_404(Empresa, id=empresa_id)
    if empresa.acceso_activo:
        empresa.activa = False
        empresa.suspension_manual = True
        empresa.save(update_fields=['activa', 'suspension_manual'])
    else:
        empresa.suspension_manual = False
        empresa.activa = True
        empresa.save(update_fields=['activa', 'suspension_manual'])
    
    if empresa.activa:
        # Activar administrativamente no cambia el período contratado.
        if hasattr(empresa, 'suscripcion') and empresa.suscripcion.esta_vencida:
            messages.warning(request, f"Empresa '{empresa.nombre}' activada, pero su suscripción está vencida.")
        else:
            messages.success(request, f"Empresa '{empresa.nombre}' activada.")
    else:
        messages.success(request, f"Empresa '{empresa.nombre}' suspendida.")
        
    return redirect('saas_empresas')


@login_required
def saas_configuracion(request):
    """Vista del SuperAdmin para configuración global del SaaS"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")
        
    # Obtener la configuración o crearla si es la primera vez (singleton)
    config, _ = ConfiguracionSaaS.objects.get_or_create(id=1)
        
    if request.method == 'POST':
        # Branding y Contacto
        config.nombre_plataforma = request.POST.get('app_name', config.nombre_plataforma)
        config.support_email = request.POST.get('support_email', config.support_email)
        config.telefono_whatsapp = request.POST.get('telefono_whatsapp', config.telefono_whatsapp)
        config.instagram_url = request.POST.get('instagram_url', config.instagram_url)
        config.facebook_url = request.POST.get('facebook_url', config.facebook_url)
        config.sitio_web = request.POST.get('sitio_web', config.sitio_web)
        config.tiktok_url = request.POST.get('tiktok_url', config.tiktok_url)
        config.x_url = request.POST.get('x_url', config.x_url)

        # Configuración SMTP
        config.smtp_host = request.POST.get('smtp_host', '')
        config.smtp_port = request.POST.get('smtp_port', 587) or 587
        config.smtp_user = request.POST.get('smtp_user', '')
        smtp_pass = request.POST.get('smtp_pass', '')
        if smtp_pass:
            config.smtp_password = smtp_pass
        config.smtp_encryption = request.POST.get('smtp_encryption', 'starttls')
        config.smtp_from_name = request.POST.get('smtp_from_name', '')
        config.smtp_from_email = request.POST.get('smtp_from_email', '')
        config.smtp_test_mode = request.POST.get('smtp_test_mode') == 'on'
        config.smtp_test_recipient = request.POST.get('smtp_test_recipient', '')
        config.smtp_max_attachment_mb = request.POST.get('smtp_max_attachment_mb', 25) or 25
        config.smtp_daily_limit = request.POST.get('smtp_daily_limit', 500) or 500
        config.smtp_retry_attempts = request.POST.get('smtp_retry_attempts', 3) or 3
        config.smtp_retry_delay_seconds = request.POST.get('smtp_retry_delay_seconds', 2) or 2
        config.smtp_last_test_status = 'pending'
        config.smtp_last_test_message = 'Configuración guardada. Pendiente de verificación.'
        config.smtp_last_test_at = timezone.now()
        
        # Pasarelas de Pago
        config.stripe_active = request.POST.get('stripe_active') == 'on'
        config.stripe_public_key = request.POST.get('stripe_public_key', '')
        stripe_secret = request.POST.get('stripe_secret', '')
        if stripe_secret:
            config.stripe_secret_key = stripe_secret

        config.paypal_active = request.POST.get('paypal_active') == 'on'
        config.paypal_client_id = request.POST.get('paypal_client_id', '')
        paypal_secret = request.POST.get('paypal_secret', '')
        if paypal_secret:
            config.paypal_secret_key = paypal_secret

        config.payphone_active = request.POST.get('payphone_active') == 'on'
        payphone_token = request.POST.get('payphone_token', '')
        if payphone_token:
            config.payphone_token = payphone_token

        config.mercadopago_active = request.POST.get('mercadopago_active') == 'on'
        mercadopago_token = request.POST.get('mercadopago_token', '')
        if mercadopago_token:
            config.mercadopago_token = mercadopago_token

        config.coinbase_active = request.POST.get('coinbase_active') == 'on'
        coinbase_api_key = request.POST.get('coinbase_api_key', '')
        if coinbase_api_key:
            config.coinbase_api_key = coinbase_api_key

        config.razorpay_active = request.POST.get('razorpay_active') == 'on'
        config.razorpay_key_id = request.POST.get('razorpay_key_id', '')
        razorpay_secret = request.POST.get('razorpay_key_secret', '')
        if razorpay_secret:
            config.razorpay_key_secret = razorpay_secret

        # Transferencia Bancaria
        config.transferencia_active = request.POST.get('transferencia_active') == 'on'
        config.banco_pichincha = request.POST.get('banco_pichincha', '')
        config.banco_pichincha_2 = request.POST.get('banco_pichincha_2', '')
        config.banco_guayaquil = request.POST.get('banco_guayaquil', '')
        config.banco_jep = request.POST.get('banco_jep', '')

        # Ajustes Globales (Settings)
        theme_color_raw = request.POST.get('theme_color', '').strip()
        if theme_color_raw:
            config.theme_color = theme_color_raw

        config.login_lockout_enabled = request.POST.get('login_lockout_enabled') == 'on'
        try:
            config.login_max_attempts = max(3, int(request.POST.get('login_max_attempts', 5)))
            config.login_lockout_minutes = max(1, int(request.POST.get('login_lockout_minutes', 15)))
        except (TypeError, ValueError):
            messages.error(request, 'Política de bloqueo no válida. Se conservaron los valores anteriores.')

        # Respaldo de sesión para superadmins sin empresa.
        session_timeout_raw = request.POST.get('session_timeout', '').strip()
        try:
            session_timeout_val = int(session_timeout_raw)
            if session_timeout_val < 5:
                raise ValueError
            config.session_timeout = session_timeout_val
        except (TypeError, ValueError):
            messages.error(
                request,
                "Duración de sesión no válida: usa minutos enteros (mínimo 5). Se mantuvo el valor anterior."
            )

        config.save()
        
        cache.delete('saas_app_name')
        cache.delete('saas_support_email')
        # El respaldo se aplica de inmediato al invalidar su caché.
        cache.delete('saas_session_timeout')

        tab_activa = request.POST.get('active_tab', 'branding')
        messages.success(request, 'Ajustes guardados.')
        return redirect(f"{reverse('saas_configuracion')}#{tab_activa}")
        
    return render(request, 'dashboard/saas_configuracion.html', {'config': config})


# Mensajes en español para los errores del correo; el detalle técnico solo va al registro.
MENSAJE_SMTP_AUTENTICACION = 'El usuario o la contraseña del correo no son correctos.'
MENSAJE_SMTP_CONEXION = 'No se pudo conectar con el servidor de correo. Revisa el servidor y el puerto.'
MENSAJE_SMTP_CIFRADO = 'Falló el cifrado TLS/SSL. Revisa el tipo de cifrado y el puerto.'
MENSAJE_SMTP_REMITENTE = 'El correo del remitente no es válido o el servidor no lo acepta.'
MENSAJE_SMTP_GENERICO = 'No se pudo enviar el correo de prueba. Revisa la configuración del servidor de correo.'
# Avisos propios de enviar_correo_saas: ya vienen en español y son seguros de mostrar.
PREFIJOS_SMTP_AVISO_PROPIO = ('Se alcanzó el límite diario', 'El adjunto supera el límite', 'El mensaje completo supera el límite')


def _mensaje_error_smtp(exc):
    """Traduce una excepción de envío de correo a un mensaje corto en español."""
    if isinstance(exc, ValueError) and str(exc).startswith(PREFIJOS_SMTP_AVISO_PROPIO):
        return str(exc)
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return MENSAJE_SMTP_AUTENTICACION
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return MENSAJE_SMTP_REMITENTE
    # ssl.SSLError y los errores de red son OSError: se revisa el cifrado primero.
    if isinstance(exc, (ssl.SSLError, smtplib.SMTPNotSupportedError)):
        return MENSAJE_SMTP_CIFRADO
    if isinstance(exc, (ConnectionError, TimeoutError, socket.timeout, socket.gaierror,
                        smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)):
        return MENSAJE_SMTP_CONEXION
    return MENSAJE_SMTP_GENERICO


@login_required
def saas_configuracion_test_smtp(request):
    """Prueba el SMTP actual o el SMTP capturado desde el formulario sin guardar."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Método no permitido.'}, status=405)

    if not es_superadmin(request.user):
        return JsonResponse({'ok': False, 'message': 'Acceso exclusivo para administradores globales.'}, status=403)

    config, _ = ConfiguracionSaaS.objects.get_or_create(id=1)
    overrides = {
        'smtp_host': request.POST.get('smtp_host', '').strip(),
        'smtp_port': request.POST.get('smtp_port', '').strip(),
        'smtp_user': request.POST.get('smtp_user', '').strip(),
        'smtp_password': request.POST.get('smtp_pass', '').strip(),
        'smtp_encryption': request.POST.get('smtp_encryption', 'starttls').strip(),
        'smtp_from_name': request.POST.get('smtp_from_name', '').strip(),
        'smtp_from_email': request.POST.get('smtp_from_email', '').strip(),
        'smtp_test_mode': request.POST.get('smtp_test_mode') == 'on',
        'smtp_test_recipient': request.POST.get('smtp_test_recipient', '').strip(),
        'smtp_retry_attempts': request.POST.get('smtp_retry_attempts', '').strip(),
        'smtp_retry_delay_seconds': request.POST.get('smtp_retry_delay_seconds', '').strip(),
        'smtp_max_attachment_mb': request.POST.get('smtp_max_attachment_mb', '').strip(),
        'smtp_daily_limit': request.POST.get('smtp_daily_limit', '').strip(),
    }

    recipient = overrides['smtp_test_recipient'] or request.user.email or config.support_email
    if not recipient:
        return JsonResponse({'ok': False, 'message': 'Indica un correo de prueba.'}, status=400)

    subject = f"Prueba SMTP - {config.nombre_plataforma or 'Tiendita SaaS'}"
    body = (
        f"Esta es una prueba de correo desde {config.nombre_plataforma or 'Tiendita SaaS'}.\n\n"
        f"Servidor: {overrides['smtp_host'] or config.smtp_host or '(sin definir)'}\n"
        f"Puerto: {overrides['smtp_port'] or config.smtp_port or '(sin definir)'}\n"
        f"Cifrado: {overrides['smtp_encryption'] or config.smtp_encryption or 'starttls'}\n"
        f"Remitente: {overrides['smtp_from_email'] or config.smtp_from_email or '(sin definir)'}\n"
    )

    try:
        smtp_config_used = obtener_config_smtp(config=config, overrides=overrides)

        html_message = f"""
        <html>
            <body style="font-family: Arial, sans-serif; background:#f8fafc; padding:24px; color:#0f172a;">
                <div style="max-width:560px; margin:0 auto; background:#fff; border:1px solid #e2e8f0; border-radius:16px; padding:28px;">
                    <h2 style="margin:0 0 12px; color:#2563eb;">{config.nombre_plataforma or 'Tiendita SaaS'}</h2>
                    <h3 style="margin:0 0 16px; color:#111827;">Prueba SMTP exitosa</h3>
                    <p style="margin:0 0 12px; color:#475569;">Este correo confirma que la configuración SMTP respondió correctamente.</p>
                    <ul style="padding-left:20px; color:#334155;">
                        <li>Servidor: {overrides['smtp_host'] or config.smtp_host or '(sin definir)'}</li>
                        <li>Puerto: {overrides['smtp_port'] or config.smtp_port or '(sin definir)'}</li>
                        <li>Cifrado: {overrides['smtp_encryption'] or config.smtp_encryption or 'starttls'}</li>
                        <li>Remitente: {overrides['smtp_from_email'] or config.smtp_from_email or config.support_email or '(sin definir)'}</li>
                        <li>Destino de prueba: {recipient}</li>
                    </ul>
                </div>
            </body>
        </html>
        """
        enviados = enviar_correo_saas(
            subject,
            body,
            [recipient],
            html_message=html_message,
            config=config,
            overrides=overrides,
            fail_silently=False,
        )
        config.smtp_last_test_status = 'success'
        success_message = f'Conexión exitosa. Correo de prueba enviado a {recipient}.'
        config.smtp_last_test_message = success_message
        config.smtp_last_test_at = timezone.now()
        config.save(update_fields=['smtp_last_test_status', 'smtp_last_test_message', 'smtp_last_test_at'])

        debug_info = {
            "host": smtp_config_used['host'],
            "port": smtp_config_used['port'],
            "user": smtp_config_used['username'],
            "from": smtp_config_used['from_email'],
            "to": recipient,
            "encryption": smtp_config_used['encryption'],
        }

        return JsonResponse({'ok': True, 'message': success_message, 'debug_info': debug_info})
    except Exception as exc:
        logger.warning("Falló la prueba SMTP (%s): %s", type(exc).__name__, exc, exc_info=True)
        mensaje = _mensaje_error_smtp(exc)
        config.smtp_last_test_status = 'error'
        config.smtp_last_test_message = mensaje
        config.smtp_last_test_at = timezone.now()
        config.save(update_fields=['smtp_last_test_status', 'smtp_last_test_message', 'smtp_last_test_at'])
        return JsonResponse({'ok': False, 'message': mensaje}, status=400)


@login_required
def saas_tickets(request):
    """Bandeja de entrada (Inbox) de Soporte Técnico para el SuperAdmin"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")
        
    ticket_id = request.GET.get('id')
    filtro_actual = request.GET.get('filtro', 'inbox')
    ticket_activo = None
    
    if request.method == 'POST' and ticket_id:
        ticket = get_object_or_404(Ticket, id=ticket_id)
        
        if 'eliminar_ticket' in request.POST and request.POST.get('eliminar_ticket') == '1':
            ticket.delete()
            messages.success(request, "El ticket fue eliminado de forma permanente.")
            return redirect(f"{reverse('saas_tickets')}?filtro={filtro_actual}")
            
        mensaje_texto = request.POST.get('mensaje', '').strip()
        nuevo_estado = request.POST.get('estado')
        adjunto = request.FILES.get('adjunto')

        # Un adjunto inválido rechaza todo el envío: ni mensaje ni cambio de estado.
        if adjunto:
            try:
                validar_adjunto_ticket(adjunto)
            except ValidationError as error:
                messages.error(request, error.messages[0])
                return redirect(f"{reverse('saas_tickets')}?id={ticket.id}&filtro={filtro_actual}")

        enviar_correo = False
        
        if mensaje_texto or adjunto:
            MensajeTicket.objects.create(ticket=ticket, remitente=request.user, mensaje=mensaje_texto, adjunto=adjunto, es_staff=True)
            enviar_correo = True
        
        if nuevo_estado and nuevo_estado != ticket.estado:
            ticket.estado = nuevo_estado
            ticket.save()
            if nuevo_estado == 'resuelto':
                messages.success(request, "Ticket archivado correctamente.")
            else:
                messages.success(request, "Estado del ticket actualizado.")
            
        # ENVÍO DE CORREO AUTOMÁTICO - Respuesta del Equipo de Soporte
        if enviar_correo and ticket.usuario and ticket.usuario.email:
            def enviar_respuesta_async():
                try:
                    mensaje_txt = f"Hola {ticket.usuario.username},\n\nEl equipo de soporte ha respondido a tu ticket #{ticket.id} ({ticket.asunto}):\n\n{mensaje_texto}\n\nSaludos,\nEquipo de Soporte"
                    
                    app_name = cache.get('saas_app_name', 'Tiendita SaaS')
                    mensaje_html = render_to_string('emails/ticket_respuesta.html', {
                        'app_name': app_name, 'ticket_id': ticket.id, 'usuario': ticket.usuario.username, 'asunto': ticket.asunto, 'respuesta': mensaje_texto
                    })
                    
                    enviar_correo_saas(
                        f"Respuesta a tu ticket #{ticket.id}",
                        mensaje_txt,
                        [ticket.usuario.email],
                        html_message=mensaje_html,
                        fail_silently=True,
                    )
                except Exception as e:
                    print(f"Error enviando respuesta de ticket: {e}")
            threading.Thread(target=enviar_respuesta_async).start()
                
        return redirect(f"{reverse('saas_tickets')}?id={ticket.id}&filtro={filtro_actual}")
        
    if filtro_actual == 'archivados':
        tickets = Ticket.objects.filter(estado='resuelto').select_related('empresa').prefetch_related('mensajes').order_by('-actualizado_en')
    else:
        tickets = Ticket.objects.exclude(estado='resuelto').select_related('empresa').prefetch_related('mensajes').order_by('-actualizado_en')
        
    if ticket_id:
        ticket_activo = get_object_or_404(Ticket, id=ticket_id)
        
    return render(request, 'dashboard/saas_tickets.html', {'tickets': tickets, 'ticket_activo': ticket_activo, 'filtro_actual': filtro_actual})


@login_required
def saas_control_panel(request):
    """Hub central de la base de datos para crear/editar todos los modelos (CRUD)"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")
        
    # Estadísticas para el header del panel
    context = {
        'total_usuarios': User.objects.count(),
        'total_planes': Plan.objects.count(),
        'total_modulos': ModuloSaaS.objects.count(),
        'total_roles': RolEmpresa.objects.count(),
        'total_empresas': Empresa.objects.count(),
    }
    
    return render(request, 'dashboard/saas_database.html', context)


# Las fechas de la suscripción se calculan solas (S6); cambiar plan o tipo no las recalcula.
AYUDA_SUSCRIPCION = {
    'plan': 'Si cambias el plan, se aplica en la próxima renovación; las fechas actuales no cambian.',
    'tipo_plan': 'Las fechas se calculan automáticamente al crear la suscripción. Un cambio de tipo se aplica en la próxima renovación.',
}


@login_required
def saas_crear_registro(request, app_label, model_name):
    """Fábrica de Formularios: Crea dinámicamente el formulario para CUALQUIER modelo"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")

    try:
        Modelo = apps.get_model(app_label, model_name)
    except LookupError:
        messages.error(request, "El módulo o tabla solicitada no existe.")
        return redirect('saas_control_panel')

    if Modelo is ComprobantePagoSuscripcion:
        # S11: un comprobante solo nace del archivo que sube el dueño; uno creado a mano ensucia el historial.
        messages.error(request, "Los comprobantes de pago no se crean a mano: los registra el dueño al subirlos.")
        return redirect('saas_pagos')
    if Modelo in MODELOS_FACTURACION:
        messages.error(request, MENSAJE_FACTURACION_SOLO_LECTURA)
        return redirect('saas_listar_registros', app_label=app_label, model_name=model_name)

    es_modelo_user = Modelo is User

    if es_modelo_user:
        # CASO ESPECIAL: el modelo User de Django necesita tratamiento distinto.
        # - 'password' no debe guardarse en texto plano: hay que usar set_password().
        # - 'groups', 'user_permissions', 'last_login', 'date_joined' no aplican
        #   a este SaaS (los permisos reales se gestionan vía UserProfile.rol).
        campos_user = ['username', 'email', 'first_name', 'last_name', 'is_active', 'is_staff', 'is_superuser']
        FormularioDinamico = modelform_factory(Modelo, fields=campos_user)
    elif Modelo is SuscripcionEmpresa:
        FormularioDinamico = modelform_factory(
            Modelo, exclude=['fecha_inicio', 'fecha_vencimiento'], help_texts=AYUDA_SUSCRIPCION,
        )
    else:
        FormularioDinamico = modelform_factory(Modelo, exclude=[])

    if request.method == 'POST':
        form = FormularioDinamico(request.POST, request.FILES)
        password_nueva = request.POST.get('password', '').strip() if es_modelo_user else None

        if es_modelo_user and not password_nueva:
            messages.error(request, "Debes asignar una contraseña para el nuevo usuario.")
            form.add_error(None, "La contraseña es obligatoria.")

        if form.is_valid() and not (es_modelo_user and not password_nueva):
            try:
                with transaction.atomic():
                    instancia = form.save(commit=False)
                    if es_modelo_user:
                        instancia.set_password(password_nueva)
                    elif Modelo is SuscripcionEmpresa:
                        instancia.iniciar_periodo()
                    instancia.save()
                    if hasattr(form, 'save_m2m'):
                        form.save_m2m()
                messages.success(request, f"Registro creado en {Modelo._meta.verbose_name.title()}.")
                return redirect('saas_control_panel')
            except IntegrityError:
                # El ModelForm ya valida duplicados/campos vacíos ANTES de llegar
                # acá (eso cae en el 'else' de abajo). Esto solo atrapa lo que la
                # validación de Django no puede prever — ej. una restricción de la
                # base de datos, o una condición de carrera con otro guardado
                # simultáneo — para que nunca se vea una página de error técnica.
                logger.warning("IntegrityError creando %s.%s", app_label, model_name, exc_info=True)
                messages.error(request, "No se pudo guardar: el registro está duplicado o falta una relación obligatoria.")
            except ValidationError as error:
                # Reglas del modelo (Lote 3b): anual→mensual, pagos revisados inmutables.
                messages.error(request, ' '.join(error.messages))
            except Exception:
                logger.exception("Error inesperado creando %s.%s", app_label, model_name)
                messages.error(request, "Error inesperado al guardar. Revisa los datos e inténtalo de nuevo.")
        else:
            form_errors_to_messages(request, form)
    else:
        form = FormularioDinamico()

    # Inyectar estilos Premium (Bootstrap) a todos los campos dinámicamente
    for field_name, field in form.fields.items():
        if isinstance(field.widget, forms.CheckboxInput):
            field.widget.attrs.update({'class': 'form-check-input ms-0 me-2', 'style': 'width: 1.5em; height: 1.5em; cursor: pointer;'})
        elif isinstance(field.widget, forms.SelectMultiple):
            # Un <select multiple> nativo requiere Ctrl/Cmd+Click para elegir
            # varios sin perder la selección anterior — muy poco intuitivo.
            # Checkboxes: cada opción se marca/desmarca con un solo click.
            nuevo_widget = forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'})
            nuevo_widget.choices = field.widget.choices  # heredar las opciones del widget original
            field.widget = nuevo_widget
        elif isinstance(field.widget, forms.Select):
            field.widget.attrs.update({'class': 'form-select form-select-lg bg-light border-0 shadow-sm', 'style': 'border-radius: 12px;'})
        elif isinstance(field.widget, forms.Textarea):
            field.widget.attrs.update({'class': 'form-control bg-light border-0 shadow-sm', 'style': 'border-radius: 12px;', 'rows': 3})
        else:
            field.widget.attrs.update({'class': 'form-control form-control-lg bg-light border-0 shadow-sm', 'style': 'border-radius: 12px;'})

    context = {
        'form': form,
        'titulo': f"Añadir {Modelo._meta.verbose_name.title()}",
        'es_modelo_user': es_modelo_user,
        'es_creacion': True,
    }
    return render(request, 'dashboard/saas_generic_form.html', context)


@login_required
def saas_listar_registros(request, app_label, model_name):
    """Fábrica de Vistas: Lista dinámicamente CUALQUIER modelo del sistema"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")

    try:
        Modelo = apps.get_model(app_label, model_name)
    except LookupError:
        messages.error(request, "El módulo o tabla solicitada no existe.")
        return redirect('saas_control_panel')

    query = sin_nul(request.GET.get('q', '')).strip()
    
    # Buscador Mágico: Busca en todos los campos de texto
    if query:
        q_objects = Q()
        for field in Modelo._meta.fields:
            if field.get_internal_type() in ['CharField', 'TextField']:
                q_objects |= Q(**{f"{field.name}__icontains": query})
        
        registros = Modelo.objects.filter(q_objects).order_by('-id')[:100] if q_objects else Modelo.objects.all().order_by('-id')[:100]
    else:
        registros = Modelo.objects.all().order_by('-id')[:100]
    
    # Obtener los campos para la tabla (excluyendo contraseñas o campos conflictivos M2M)
    campos = [f for f in Modelo._meta.fields if f.name not in ['password']]
        
    campos = campos[:6] # Limitar a un máximo de 6 columnas para no desbordar la pantalla
    
    registros_data = []
    for reg in registros:
        fila = []
        for campo in campos:
            # Obtener el valor legible (ej: en lugar de 'en_progreso', mostrar 'En Progreso')
            if hasattr(reg, f'get_{campo.name}_display'):
                valor = getattr(reg, f'get_{campo.name}_display')()
            else:
                valor = getattr(reg, campo.name)
            fila.append(valor)
        registros_data.append({
            'id': reg.id,
            'fila': fila,
            'puede_renovarse': getattr(reg, 'puede_renovarse', False),
        })

    context = {
        'titulo': f"Directorio de {Modelo._meta.verbose_name_plural.title()}",
        'modelo_nombre': Modelo._meta.verbose_name.title(),
        'app_label': app_label,
        'model_name': model_name,
        'campos': campos,
        'registros_data': registros_data,
        'permite_eliminar': Modelo not in MODELOS_SIN_BORRADO,
    }
    return render(request, 'dashboard/saas_generic_list.html', context)


def _volver_de_renovar(request):
    """Vuelve a la lista de donde salió el formulario (`next`), solo si es una ruta propia."""
    destino = request.POST.get('next', '')
    if destino and url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return redirect(destino)
    return redirect('saas_listar_registros', app_label='empresas', model_name='suscripcionempresa')


@login_required
def saas_cancelar_suscripcion(request, subscription_id):
    """Lote 3b (S2): cancela (no renovar) una suscripción, con confirmación. Solo superadmin.

    GET muestra la confirmación; POST cancela. La empresa conserva el acceso hasta el vencimiento.
    """
    if not es_superadmin(request.user):
        raise PermissionDenied("Acción no permitida.")
    suscripcion = get_object_or_404(SuscripcionEmpresa.objects.select_related('empresa', 'plan'), id=subscription_id)
    if request.method == 'POST':
        with transaction.atomic():
            bloqueada = SuscripcionEmpresa.objects.select_for_update().get(pk=suscripcion.pk)
            cancelada = bloqueada.cancelar(request.user)
        nombre = suscripcion.empresa.nombre
        if cancelada:
            vence = timezone.localtime(bloqueada.fecha_vencimiento).strftime('%d/%m/%Y')
            messages.success(request, f"La suscripción de {nombre} quedó cancelada: no se renueva y sigue activa hasta el {vence}.")
        else:
            messages.info(request, f"La suscripción de {nombre} ya estaba cancelada.")
        return _volver_de_renovar(request)
    return render(request, 'dashboard/confirmar_cancelar_suscripcion.html', {
        'suscripcion': suscripcion,
        'next': request.GET.get('next', ''),
    })


@login_required
def saas_renovar_suscripcion(request, subscription_id):
    """Renueva una suscripción desde el Control Panel SaaS."""
    if not es_superadmin(request.user) or request.method != 'POST':
        raise PermissionDenied("Acción no permitida.")

    suscripcion = get_object_or_404(
        SuscripcionEmpresa.objects.select_related('empresa', 'plan'),
        id=subscription_id,
    )
    if not suscripcion.plan:
        messages.error(request, f"{suscripcion.empresa.nombre} no tiene un plan asignado.")
        return _volver_de_renovar(request)
    if not suscripcion.puede_renovarse:
        messages.error(request, suscripcion.mensaje_fuera_de_ventana())
        return _volver_de_renovar(request)

    suscripcion.renovar()
    empresa = suscripcion.empresa
    reactivada = False
    if not empresa.suspension_manual and not empresa.activa:
        empresa.activa = True
        empresa.save(update_fields=['activa'])
        reactivada = True

    periodo = 'un año' if suscripcion.tipo_plan == 'anual' else 'un mes'
    mensaje = f"Suscripción de {empresa.nombre} renovada por {periodo}."
    if reactivada:
        mensaje += " La empresa fue reactivada automáticamente."
    elif empresa.suspension_manual:
        mensaje += " La suspensión administrativa se mantiene."
    messages.success(request, mensaje)
    return _volver_de_renovar(request)


def _requiere_superadmin_post(request):
    """Las acciones sobre pagos son solo del superadmin y solo por POST (nunca por GET)."""
    if not es_superadmin(request.user) or request.method != 'POST':
        raise PermissionDenied("Acción no permitida.")


@login_required
def saas_pagos(request):
    """Comprobantes de pago (transferencia o tarjeta) subidos por las empresas: pendientes primero (S11)."""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")

    pagos = (
        ComprobantePagoSuscripcion.objects.select_related('empresa', 'plan', 'creado_por', 'revisado_por')
        .annotate(orden=Case(When(estado='pendiente', then=Value(0)), default=Value(1)))
        .order_by('orden', '-creado_en')[:200]
    )
    pendientes = ComprobantePagoSuscripcion.objects.filter(estado='pendiente').count()
    return render(request, 'dashboard/saas_pagos.html', {'pagos': pagos, 'pendientes': pendientes})


def _pago_ya_revisado(request, pago):
    messages.warning(
        request,
        f"El pago de {pago.empresa.nombre} ya fue revisado ({pago.get_estado_display().lower()}). Sin cambios.",
    )
    return redirect('saas_pagos')


@login_required
def saas_aprobar_pago(request, pago_id):
    """Aprueba un comprobante: renueva la suscripción con el plan y tipo pagados y reactiva la empresa.

    Un pago pagado extiende el plan aunque falten más de 7 días para vencer (la ventana de S3 es
    para la renovación manual sin pago): `renovar()` suma desde `fecha_vencimiento`, así que la
    empresa no pierde ningún día. Se aprueba una sola vez: la fila se bloquea y se revisa su estado.
    """
    _requiere_superadmin_post(request)

    with transaction.atomic():
        pago = get_object_or_404(ComprobantePagoSuscripcion.objects.select_for_update(), id=pago_id)
        if pago.estado != 'pendiente':
            return _pago_ya_revisado(request, pago)

        empresa = pago.empresa
        suscripcion = SuscripcionEmpresa.objects.select_for_update().filter(empresa=empresa).first()
        if suscripcion is not None and suscripcion.esta_cancelada:
            # Lote 3b (S2): una suscripción cancelada no se renueva; el comprobante sigue pendiente.
            messages.error(request, SuscripcionEmpresa.MENSAJE_CANCELADA)
            return redirect('saas_pagos')
        if suscripcion is not None and suscripcion.error_tipo_para(pago.tipo_plan):
            # Lote 3b (S1): el comprobante sigue pendiente; el superadmin lo rechaza o espera al vencimiento.
            messages.error(request, SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL)
            return redirect('saas_pagos')
        if suscripcion is None:
            suscripcion = SuscripcionEmpresa(empresa=empresa, plan=pago.plan, tipo_plan=pago.tipo_plan)
            suscripcion.iniciar_periodo()
            suscripcion.save()
        else:
            suscripcion.renovar(plan=pago.plan, tipo_plan=pago.tipo_plan)

        reactivada = False
        if not empresa.suspension_manual and not empresa.activa:
            empresa.activa = True
            empresa.save(update_fields=['activa'])
            reactivada = True

        pago.estado = 'aprobado'
        pago.revisado_por = request.user
        pago.revisado_en = timezone.now()
        pago.save(update_fields=['estado', 'revisado_por', 'revisado_en'])

    periodo = 'un año' if pago.tipo_plan == 'anual' else 'un mes'
    mensaje = f"Pago aprobado: {empresa.nombre} renovó el plan {pago.plan.nombre} por {periodo}."
    if reactivada:
        mensaje += " La empresa fue reactivada automáticamente."
    elif empresa.suspension_manual:
        mensaje += " La suspensión administrativa se mantiene."
    messages.success(request, mensaje)
    return redirect('saas_pagos')


@login_required
def saas_rechazar_pago(request, pago_id):
    """Rechaza un comprobante con un motivo que el dueño verá en su pantalla de pago."""
    _requiere_superadmin_post(request)

    motivo = request.POST.get('motivo', '').strip()[:500]
    if not motivo:
        messages.error(request, "Escribe el motivo del rechazo para que el dueño sepa qué corregir.")
        return redirect('saas_pagos')

    with transaction.atomic():
        pago = get_object_or_404(ComprobantePagoSuscripcion.objects.select_for_update(), id=pago_id)
        if pago.estado != 'pendiente':
            return _pago_ya_revisado(request, pago)
        pago.estado = 'rechazado'
        pago.motivo_rechazo = motivo
        pago.revisado_por = request.user
        pago.revisado_en = timezone.now()
        pago.save(update_fields=['estado', 'motivo_rechazo', 'revisado_por', 'revisado_en'])

    messages.success(request, f"Pago de {pago.empresa.nombre} rechazado. El dueño verá el motivo.")
    return redirect('saas_pagos')


# Lote 3c (S5): las facturas y sus pagos no se editan ni se borran desde el CRUD genérico.
MODELOS_FACTURACION = (Venta, DetalleVenta, ComprobantePago)
MENSAJE_FACTURACION_SOLO_LECTURA = ("Las facturas no se editan ni se borran desde aquí: "
                                    "se corrigen o anulan desde Ventas, y los pedidos desde el panel de pedidos.")


@login_required
def saas_editar_registro(request, app_label, model_name, object_id):
    """Fábrica de Edición: Edita cualquier registro existente de manera automática"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")

    try:
        Modelo = apps.get_model(app_label, model_name)
    except LookupError:
        messages.error(request, "El módulo o tabla solicitada no existe.")
        return redirect('saas_control_panel')

    instancia = get_object_or_404(Modelo, id=object_id)
    if Modelo is ComprobantePagoSuscripcion:
        # S11: aprobar o rechazar renueva o informa al dueño; editar el estado a mano no haría nada de eso.
        messages.error(request, "Los comprobantes de pago no se editan: apruébalos o recházalos desde Pagos.")
        return redirect('saas_pagos')
    if Modelo in MODELOS_FACTURACION:
        messages.error(request, MENSAJE_FACTURACION_SOLO_LECTURA)
        return redirect('saas_listar_registros', app_label=app_label, model_name=model_name)
    es_modelo_user = Modelo is User

    if es_modelo_user:
        campos_user = ['username', 'email', 'first_name', 'last_name', 'is_active', 'is_staff', 'is_superuser']
        FormularioDinamico = modelform_factory(Modelo, fields=campos_user)
    elif Modelo is SuscripcionEmpresa:
        FormularioDinamico = modelform_factory(
            Modelo, exclude=['fecha_inicio', 'fecha_vencimiento'], help_texts=AYUDA_SUSCRIPCION,
        )
    elif Modelo is Venta:
        # El estado de un pedido solo cambia desde el panel de pedidos: el stock descontado se deriva de él.
        FormularioDinamico = modelform_factory(Modelo, exclude=['estado'])
    else:
        FormularioDinamico = modelform_factory(Modelo, exclude=[])

    if request.method == 'POST':
        form = FormularioDinamico(request.POST, request.FILES, instance=instancia)
        password_nueva = request.POST.get('password', '').strip() if es_modelo_user else None

        if form.is_valid():
            try:
                with transaction.atomic():
                    instancia_guardada = form.save(commit=False)
                    if es_modelo_user and password_nueva:
                        # Solo se cambia la contraseña si el admin escribió algo en el campo.
                        instancia_guardada.set_password(password_nueva)
                    instancia_guardada.save()
                    if hasattr(form, 'save_m2m'):
                        form.save_m2m()
                messages.success(request, f"Registro actualizado en {Modelo._meta.verbose_name.title()}.")
                return redirect('saas_listar_registros', app_label=app_label, model_name=model_name)
            except IntegrityError:
                logger.warning("IntegrityError editando %s.%s #%s", app_label, model_name, object_id, exc_info=True)
                messages.error(request, "No se pudo guardar: el dato está duplicado o falta una relación obligatoria.")
            except ValidationError as error:
                # Reglas del modelo (Lote 3b): anual→mensual, pagos revisados inmutables.
                messages.error(request, ' '.join(error.messages))
            except Exception:
                logger.exception("Error inesperado editando %s.%s #%s", app_label, model_name, object_id)
                messages.error(request, "Error inesperado al guardar. Revisa los datos e inténtalo de nuevo.")
        else:
            form_errors_to_messages(request, form)
    else:
        form = FormularioDinamico(instance=instancia)

    # Aplicar estilos Bootstrap
    for field_name, field in form.fields.items():
        if isinstance(field.widget, forms.CheckboxInput):
            field.widget.attrs.update({'class': 'form-check-input ms-0 me-2', 'style': 'width: 1.5em; height: 1.5em; cursor: pointer;'})
        elif isinstance(field.widget, forms.SelectMultiple):
            nuevo_widget = forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'})
            nuevo_widget.choices = field.widget.choices  # heredar las opciones del widget original
            field.widget = nuevo_widget
        elif isinstance(field.widget, forms.Select) or isinstance(field.widget, forms.Textarea) or isinstance(field.widget, forms.TextInput):
            field.widget.attrs.update({'class': 'form-control form-control-lg bg-light border-0 shadow-sm', 'style': 'border-radius: 12px;'})

    context = {
        'form': form,
        'titulo': f"Editar {Modelo._meta.verbose_name.title()} #{object_id}",
        'es_modelo_user': es_modelo_user,
        'es_creacion': False,
    }
    return render(request, 'dashboard/saas_generic_form.html', context)


# S7: borrar una empresa arrastra todos sus datos y borrar su suscripción deja acceso gratis.
MODELOS_SIN_BORRADO = (Empresa, SuscripcionEmpresa, ComprobantePagoSuscripcion, PagoSuscripcion)
MENSAJE_SIN_BORRADO = "Las empresas y sus suscripciones no se borran: para dar de baja una empresa, desactívala."
MENSAJE_COMPROBANTE_SIN_BORRADO = "Los comprobantes de pago no se borran: son el historial de cobros."


@login_required
def saas_eliminar_registro(request, app_label, model_name, object_id):
    """Fábrica de Eliminación: Borra dinámicamente un registro"""
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")

    try:
        Modelo = apps.get_model(app_label, model_name)
    except LookupError:
        messages.error(request, "El módulo o tabla solicitada no existe.")
        return redirect('saas_control_panel')

    instancia = get_object_or_404(Modelo, id=object_id)
    if request.method == 'POST' and Modelo in MODELOS_FACTURACION:
        messages.error(request, MENSAJE_FACTURACION_SOLO_LECTURA)
        return redirect('saas_listar_registros', app_label=app_label, model_name=model_name)
    if request.method == 'POST':
        if Modelo in MODELOS_SIN_BORRADO:
            messages.error(
                request,
                MENSAJE_COMPROBANTE_SIN_BORRADO if Modelo in (ComprobantePagoSuscripcion, PagoSuscripcion) else MENSAJE_SIN_BORRADO,
            )
            return redirect('saas_listar_registros', app_label=app_label, model_name=model_name)
        try:
            instancia.delete()
            messages.success(request, "Registro eliminado exitosamente.")
        except (ProtectedError, RestrictedError):
            # El modelo tiene on_delete=PROTECT/RESTRICT en alguna FK que apunta
            # a este registro (ej. un Plan con empresas todavía suscritas a él).
            # Sin este try/except, Django mostraba la página de error técnica en
            # vez de explicar por qué no se puede borrar.
            messages.error(request, "No se puede eliminar: hay otros registros del sistema que dependen de este.")
        except IntegrityError:
            logger.warning("IntegrityError eliminando %s.%s #%s", app_label, model_name, object_id, exc_info=True)
            messages.error(request, "No se pudo eliminar: lo impide una restricción de la base de datos.")
        except ValidationError as error:
            # Reglas del modelo (Lote 3b): anual→mensual, pagos revisados inmutables.
            messages.error(request, ' '.join(error.messages))
        except Exception:
            logger.exception("Error inesperado eliminando %s.%s #%s", app_label, model_name, object_id)
            messages.error(request, "Error inesperado al eliminar el registro.")

    return redirect('saas_listar_registros', app_label=app_label, model_name=model_name)


@login_required
def dashboard_tenant(request):
    """Dashboard OPERATIVO exclusivo para la Empresa (Dueño y Empleados)"""
    # CORRECCIÓN: un superadmin NUNCA debe poder ver el dashboard de
    # negocio de un tenant. Antes esta vista solo chequeaba
    # request.empresa — que en teoría nunca debería estar seteado para
    # un superadmin (TenantMiddleware no se lo asigna), PERO un
    # UserProfile legado/fantasma (de antes del fix del context
    # processor que los creaba automáticamente) puede tener una empresa
    # asociada, filtrando acá igual. is_superuser es la única fuente de
    # verdad y se chequea primero, sin importar qué diga cualquier
    # UserProfile — fantasma o no.
    if es_superadmin(request.user):
        return redirect('dashboard_saas')

    empresa = getattr(request, 'empresa', None)
    if not empresa:
        return redirect('onboarding')

    es_dueno = getattr(getattr(request.user, 'profile', None), 'rol', '') == ROLE_OWNER

    # Dashboard = "¿cómo voy hoy?": comparativas cortas y alertas operativas.
    # El análisis profundo (tendencias, rentabilidad, rankings) vive en Reportes.
    ahora = timezone.now()
    # Lote 3a: cada sección solo con su módulo en el plan; sin él, la sección queda vacía (ni se calcula).
    modulos = modulos_del_plan(empresa)
    ve_ventas, ve_productos, ve_clientes = 'ventas' in modulos, 'productos' in modulos, 'clientes' in modulos
    resumen = est.resumen_hoy(empresa, ahora) if ve_ventas else None
    inicio_mes = timezone.localtime(ahora).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    utilidad_mes = None
    if es_dueno and ve_ventas:
        resumen_rent = _obtener_metricas_rentabilidad_seguras(empresa, inicio_mes).get('resumen', {})
        utilidad_mes = resumen_rent.get('utilidad_total', 0)

    context = {
        'empresa': empresa,
        'es_dueno': es_dueno,
        'resumen': resumen,
        'utilidad_mes': utilidad_mes,
        'productos_activos': (Producto.objects.filter(empresa=empresa, estado='disponible').count()
                              if ve_productos else None),
        'nuevos_clientes': (Cliente.objects.filter(empresas=empresa, creado_en__gte=inicio_mes).count()
                            if ve_clientes else None),
        'umbral_stock_bajo': est.umbral_stock_bajo(empresa),
        'stock_bajo': est.productos_stock_bajo(empresa) if ve_productos else [],
        'acumulado_json': est.acumulado_mes_vs_anterior(empresa, ahora) if ve_ventas else {},
        'estados_json': est.ventas_por_estado(empresa, ahora - timedelta(days=30)) if ve_ventas else [],
        'puede_ver_pedidos': _puede_ver_pedidos(request.user),
    }
    # Pedidos de hoy por estado: solo para quien puede ver pedidos; los demás ni reciben los datos.
    if context['puede_ver_pedidos']:
        context['tablero_pedidos'] = est.pedidos_de_hoy_por_estado(empresa, ahora)
    # Aviso del asistente de configuración: solo el dueño y solo mientras falte algo obligatorio.
    if es_dueno:
        configuracion = estado_configuracion(empresa)
        if not configuracion['obligatorios_completos']:
            context['configuracion'] = configuracion
    return render(request, 'dashboard/tenant_dashboard.html', context)


@login_required
@requiere_modulo('reportes')
def tenant_reportes(request):
    """Módulo Avanzado de Reportes y Estadísticas para el Dueño"""
    # CORRECCIÓN: mismo caso que dashboard_tenant — un superadmin nunca
    # debe ver reportes de negocio de un tenant, sin importar qué diga
    # un UserProfile legado/fantasma.
    if es_superadmin(request.user):
        return redirect('dashboard_saas')

    empresa = getattr(request, 'empresa', None)
    if not empresa:
        return redirect('onboarding')

    es_dueno = getattr(getattr(request.user, 'profile', None), 'rol', '') == ROLE_OWNER
        
    # Filtro de días (Predeterminado a 30)
    try:
        dias = int(request.GET.get('dias', 30))
    except ValueError:
        dias = 30
    if dias not in PERIODOS_REPORTE:
        dias = 30
        
    # Desde el inicio del día, para que los KPIs coincidan con la serie diaria.
    fecha_inicio = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=dias - 1)
    
    # Solo ventas cobradas: ingresos, conteos, rankings y las exportaciones del período (S3, L28).
    ventas_periodo = Venta.objects.filter(
        empresa=empresa, fecha__gte=fecha_inicio, estado__in=ESTADOS_COBRADOS,
    ).select_related('cliente')
    metricas_rentabilidad = _obtener_metricas_rentabilidad_seguras(empresa, fecha_inicio) if es_dueno else {}
    
    tipo_exportacion = request.GET.get('export')
    if tipo_exportacion in ['csv', 'excel']:
        if tipo_exportacion == 'excel':
            response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            response['Content-Disposition'] = f'attachment; filename="reporte_ventas_{dias}_dias.xlsx"'
            
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Ventas"
            
            # --- TÍTULOS SUPERIORES ---
            ws.append([f"REPORTE DE VENTAS - {empresa.nombre.upper()}"])
            ws.append([f"Período: Últimos {dias} días"])
            ws.append([])
            
            # --- CABECERAS DE TABLA ---
            headers = ['ID Venta', 'Fecha', 'Cliente', 'Subtotal', 'Descuento', 'Total', 'Estado', 'Origen']
            ws.append(headers)
            
            # Estilos de Títulos y Cabeceras
            ws['A1'].font = Font(size=14, bold=True, color="1F2937")
            ws['A2'].font = Font(italic=True, color="6B7280")
            
            fill_header = PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
            font_header = Font(color="FFFFFF", bold=True)
            thin_border = Border(left=Side(style='thin', color='4F46E5'), right=Side(style='thin', color='4F46E5'), top=Side(style='thin', color='4F46E5'), bottom=Side(style='thin', color='4F46E5'))
            
            for col_num in range(1, len(headers) + 1):
                cell = ws.cell(row=4, column=col_num)
                cell.fill = fill_header
                cell.font = font_header
                cell.alignment = Alignment(horizontal='center', vertical='center')
                cell.border = thin_border
                
            # Estilos estrictos para las celdas de datos
            fill_blanco = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
            fill_gris = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")
            borde_datos = Border(
                left=Side(style='thin', color='E5E7EB'), right=Side(style='thin', color='E5E7EB'), 
                top=Side(style='thin', color='E5E7EB'), bottom=Side(style='thin', color='E5E7EB')
            )
            align_datos = Alignment(horizontal='left', vertical='center', wrap_text=False)
            align_centro = Alignment(horizontal='center', vertical='center', wrap_text=False)
            
            for row_idx, v in enumerate(ventas_periodo.order_by('-fecha'), start=5):
                cliente_nombre = v.cliente.nombre if v.cliente else 'Consumidor Final'
                
                try:
                    estado = v.get_estado_display()
                except AttributeError:
                    estado = getattr(v, 'estado', 'Completada')
                try:
                    origen = v.get_origen_display()
                except AttributeError:
                    origen = getattr(v, 'origen', 'Manual')
                    
                data_row = [
                    v.id, v.fecha.strftime("%Y-%m-%d %H:%M"), cliente_nombre, 
                    float(v.subtotal) if v.subtotal else 0, 
                    float(v.descuento) if v.descuento else 0, 
                    float(v.total) if v.total else 0, 
                    estado, origen
                ]
                
                # Inyectamos una barrera invisible (espacio) al final de la fila
                # para forzar a Excel a recortar la última columna y evitar desbordamientos
                data_row.append(" ")
                ws.append(data_row)
                
                # Aplicar color alternado (Zebra Striping)
                current_fill = fill_blanco if row_idx % 2 == 1 else fill_gris
                
                # Aplicar estilos, bordes y alineación a TODAS las celdas de la fila
                for col_num in range(1, len(headers) + 1):
                    cell = ws.cell(row=row_idx, column=col_num)
                    cell.fill = current_fill
                    cell.border = borde_datos
                    if col_num in [4, 5, 6]:
                        cell.number_format = '"$"#,##0.00'
                        cell.alignment = align_centro
                    elif col_num in [1, 2, 7, 8]:
                        cell.alignment = align_centro
                    else:
                        cell.alignment = align_datos
                        
            # Aplicar anchos estrictos y controlados para la tabla de Ventas
            anchos = {'A': 10, 'B': 18, 'C': 22, 'D': 12, 'E': 12, 'F': 12, 'G': 12, 'H': 16}
            for col, ancho in anchos.items():
                ws.column_dimensions[col].width = ancho
                
            wb.save(response)
            return response
        else:
            response = HttpResponse(content_type='text/csv; charset=utf-8')
            response['Content-Disposition'] = f'attachment; filename="reporte_ventas_{dias}_dias.csv"'
            response.write(u'\ufeff'.encode('utf8'))  # BOM para tildes
            writer = csv.writer(response)
            
            # --- TÍTULOS SUPERIORES CSV ---
            writer.writerow([f"REPORTE DE VENTAS - {empresa.nombre.upper()}"])
            writer.writerow([f"Período: Últimos {dias} días"])
            writer.writerow([])
            writer.writerow(['ID Venta', 'Fecha', 'Cliente', 'Subtotal', 'Descuento', 'Total', 'Estado', 'Origen'])
        
        for v in ventas_periodo.order_by('-fecha'):
            cliente_nombre = v.cliente.nombre if v.cliente else 'Consumidor Final'
            
            try:
                estado = v.get_estado_display()
            except AttributeError:
                estado = getattr(v, 'estado', 'Completada')
            try:
                origen = v.get_origen_display()
            except AttributeError:
                origen = getattr(v, 'origen', 'Manual')
                
            writer.writerow([
                v.id, 
                v.fecha.strftime("%Y-%m-%d %H:%M"), 
                cliente_nombre, 
                v.subtotal, 
                v.descuento, 
                v.total, 
                estado,
                origen
            ])
        return response
        
    # Reportes = análisis del período elegido. Ingreso = solo lo cobrado.
    ahora = timezone.now()
    kpis = est.kpis_periodo(empresa, fecha_inicio)
    kpis_anterior = est.kpis_periodo(empresa, fecha_inicio - timedelta(days=dias), fecha_inicio)
    resumen_rent = metricas_rentabilidad.get('resumen', {})

    top_clientes = (
        est.ventas_cobradas(empresa, fecha_inicio).filter(cliente__isnull=False)
        .values('cliente__nombre', 'cliente__ruc_cedula')
        .annotate(num_compras=Count('id'), total_comprado=Sum('total'))
        .order_by('-total_comprado')[:10]
    )

    serie = est.serie_ingresos_utilidad(empresa, dias, ahora)
    if not es_dueno:
        # La utilidad y el margen son solo del dueño: ni siquiera viajan en el HTML.
        serie.pop('utilidad', None)
        serie.pop('margen', None)

    context = {
        'empresa': empresa, 'dias': dias, 'periodos': PERIODOS_REPORTE, 'es_dueno': es_dueno,
        'kpis': kpis,
        'var_ingresos': est.variacion_pct(kpis['ingresos'], kpis_anterior['ingresos']),
        'var_ventas': est.variacion_pct(kpis['ventas'], kpis_anterior['ventas']),
        'var_ticket': est.variacion_pct(kpis['ticket'], kpis_anterior['ticket']),
        'var_clientes': est.variacion_pct(kpis['clientes'], kpis_anterior['clientes']),
        'utilidad_total': resumen_rent.get('utilidad_total', 0),
        'rentabilidad_promedio': resumen_rent.get('rentabilidad_promedio', 0),
        'top_clientes': top_clientes,
        'top_productos_rentables': metricas_rentabilidad.get('top_rentabilidad', [])[:8],
        'serie_json': serie,
        'mapa_calor': est.mapa_calor(empresa, fecha_inicio),
        'pareto': est.pareto_productos(empresa, fecha_inicio),
        'clientes_tipo': est.clientes_nuevos_vs_recurrentes(empresa, fecha_inicio),
        'categorias_json': metricas_rentabilidad.get('categorias_rentables', []) if es_dueno else [],
    }
    return render(request, 'dashboard/tenant_reportes.html', context)


@xframe_options_sameorigin
def tienda_publica(request, slug):
    """Landing page / Catálogo público dinámico del cliente final"""
    # Buscamos la empresa sin importar si está activa o no
    empresa = get_object_or_404(Empresa, slug=slug)
    
    # Verificamos si la tienda está suspendida (por administración o por falta de pago)
    suspendida = False
    if not empresa.activa:
        suspendida = True
    elif not empresa.acceso_activo:  # vencida o sin suscripción (S7)
        suspendida = True
    elif not tienda_abierta(empresa):  # Lote 3a (S4): su plan no incluye la tienda
        suspendida = True
        
    if suspendida:
        return render(request, 'dashboard/tienda_publica.html', {'empresa': empresa, 'suspendida': True})

    try:  # Mega sistema F4: visita a la tienda propia (sin IP, una por sesión y día); nunca rompe la tienda
        visitas_tienda.registrar(request, empresa, 'directo')
    except Exception:
        logger.exception('No se pudo contar la visita de la tienda %s', empresa.pk)

    # OPTIMIZACIÓN: Obtener todos los productos y ordenar para que los disponibles salgan primero
    productos = Producto.objects.filter(empresa=empresa).select_related('tipo_producto').order_by('estado', '-creado_en')
    
    # OPTIMIZACIÓN: Delegar la agrupación a la Base de Datos (Ahorro de CPU y RAM)
    categorias = Producto.objects.filter(empresa=empresa).exclude(categoria='').values_list('categoria', flat=True).distinct().order_by('categoria')
    
    context = {
        'empresa': empresa, 'productos': productos, 'categorias': categorias, 'suspendida': False,
        # Solo para el desglose estimado del carrito; el servidor recalcula IVA y total al crear el pedido (S2).
        'porcentaje_iva': porcentaje_iva_tienda(empresa),
        # Tienda T2: cuenta del cliente de ESTA tienda (None si no ingresó).
        'cuenta_cliente': cuenta_de_la_sesion(request, empresa),
        # Tienda T4a: formas de entrega activas y zonas con su tarifa.
        'ajustes_tienda': AjustesTienda.de(empresa),
        'zonas_envio': ZonaEnvio.activas_de(empresa),
    }
    return render(request, 'dashboard/tienda_publica.html', context)


@login_required
def saas_equipo(request):
    """
    Gestión de administradores globales del sistema (SaaS).
    
    """
    if not es_superadmin(request.user):
        raise PermissionDenied("Acceso exclusivo para administradores globales.")

    admins = User.objects.filter(is_superuser=True).select_related('profile').order_by('-date_joined')

    if request.method == 'POST':
        action = request.POST.get('action', 'crear')

        if action == 'crear':
            username = request.POST.get('username')
            email = request.POST.get('email')
            password = request.POST.get('password')

            if username and email and password:
                try:
                    with transaction.atomic():
                        # is_superuser=True es lo único que convierte a este User en
                        # administrador global — es_superadmin() es la única fuente
                        # de verdad (ver usuarios.utils.es_superadmin). Un superadmin
                        # NUNCA tiene fila en UserProfile: no hay nada más que crear
                        # ni inicializar acá además del User nativo de Django.
                        user = User.objects.create_user(username=username, email=email, password=password)
                        user.is_staff = True  # Para que puedan acceder al /admin/ nativo si se requiere
                        user.is_superuser = True
                        user.save()

                        messages.success(request, f"Administrador {username} añadido al equipo.")
                except Exception:
                    messages.error(request, "No se pudo crear el administrador: el usuario o correo ya existe.")

        elif action == 'eliminar':
            admin_id = request.POST.get('admin_id')
            target = get_object_or_404(User, id=admin_id, is_superuser=True)

            if target == request.user:
                messages.error(request, "No puedes eliminar tu propia cuenta.")
            else:
                username = target.username
                target.delete()
                messages.success(request, f"Administrador {username} eliminado del equipo.")

        elif action == 'suspender':
            admin_id = request.POST.get('admin_id')
            target = get_object_or_404(User, id=admin_id, is_superuser=True)

            if target == request.user:
                messages.error(request, "No puedes suspender tu propia cuenta.")
            else:
                target.is_active = False
                target.save(update_fields=['is_active'])
                messages.success(request, f"Administrador {target.username} suspendido correctamente.")

        return redirect('saas_equipo')

    return render(request, 'dashboard/saas_equipo.html', {'admins': admins})