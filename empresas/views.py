import hashlib
import json
import logging
import os
import threading
from datetime import timedelta

import requests
import stripe
from paypalcheckoutsdk.core import SandboxEnvironment
from paypalcheckoutsdk.orders import OrdersCreateRequest
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from decimal import Decimal
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from django.views.decorators.http import require_POST, require_safe

from tiendita_project.subidas import renombrar_con_extension, validar_adjunto_ticket, validar_imagen
from tiendita_project.utils import cerrar_sesiones_de_usuario
from usuarios.utils import es_superadmin
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile
from .configuracion_inicial import estado_configuracion
from .forms import CuentaBancariaForm, DatosTiendaForm, DisenoTiendaForm, HorariosSemanaForm
from .mail_utils import enviar_correo_saas
from .mixins import requiere_modulo, requiere_rol_dueño
from .validators import MENSAJE_COLOR_INVALIDO, es_color_hex, mensaje_color_invalido
from . import pagos
from .pagos import PayPalHttpClient
from .models import (
    COLOR_MARCA_POR_DEFECTO, AjustesTienda, ZonaEnvio,
    MAX_TAMANO_COMPROBANTE, TIPO_POR_EXTENSION_COMPROBANTE, ComprobantePagoSuscripcion, ConfiguracionSaaS,
    CuentaBancaria, Empresa, MensajeTicket, PagoSuscripcion, Plan, SuscripcionEmpresa, Ticket,
    tipo_real_de_comprobante,
)

logger = logging.getLogger(__name__)


@login_required
@requiere_rol_dueño
def lista_roles(request):
    """Gestión de roles personalizados de la empresa"""
    roles = RolEmpresa.objects.filter(empresa=request.empresa).prefetch_related('modulos_permitidos')

    for r in roles:
        r.permisos_json = json.dumps(r.permisos_detallados)
        r.modulos_ids = ",".join(str(m.id) for m in r.modulos_permitidos.all())

    modulos = ModuloSaaS.objects.all()

    if request.method == 'POST':
        nombre = request.POST.get('nombre')
        modulos_ids = request.POST.getlist('modulos')
        action = request.POST.get('action', 'crear')
        rol_id = request.POST.get('rol_id')

        if nombre:
            # Recolectar permisos granulares del formulario (UI)
            permisos_json = {}
            if modulos_ids:
                modulos_objs = ModuloSaaS.objects.filter(id__in=modulos_ids)
                for mod in modulos_objs:
                    perms = request.POST.getlist(f'permisos_{mod.codigo}')
                    if request.POST.get('granular_ui') == 'true':
                        if 'ver' not in perms:
                            perms.append('ver')
                        permisos_json[mod.codigo] = perms
                    else:
                        # Si no viene de la nueva UI, otorga Full Access por compatibilidad
                        permisos_json[mod.codigo] = ['ver', 'crear', 'editar', 'eliminar']

            if action == 'crear':
                if RolEmpresa.objects.filter(empresa=request.empresa, nombre__iexact=nombre).exists():
                    messages.error(request, f"Ya existe un rol con el nombre '{nombre}'.")
                else:
                    rol = RolEmpresa.objects.create(empresa=request.empresa, nombre=nombre)
                    if modulos_ids:
                        rol.modulos_permitidos.set(modulos_ids)
                    rol.permisos_detallados = permisos_json
                    rol.save()
                    messages.success(request, f"Rol '{nombre}' creado exitosamente.")

            elif action == 'editar' and rol_id:
                rol = get_object_or_404(RolEmpresa, id=rol_id, empresa=request.empresa)
                rol.nombre = nombre
                rol.permisos_detallados = permisos_json
                rol.save()
                rol.modulos_permitidos.set(modulos_ids)
                messages.success(request, f"Rol '{nombre}' actualizado exitosamente.")

            elif action == 'eliminar' and rol_id:
                rol = get_object_or_404(RolEmpresa, id=rol_id, empresa=request.empresa)
                nombre_rol = rol.nombre
                rol.delete()
                messages.success(request, f"Rol '{nombre_rol}' eliminado. Los empleados asociados han perdido sus accesos hasta que les asignes un nuevo rol.")

            return redirect('lista_roles')

    return render(request, 'empresas/roles.html', {'roles': roles, 'modulos': modulos})


@login_required
@requiere_rol_dueño
def lista_empleados(request):
    """Gestión de empleados de la empresa"""
    empleados = UserProfile.objects.filter(empresa=request.empresa, rol='employee').select_related('user', 'cargo')
    roles = RolEmpresa.objects.filter(empresa=request.empresa)

    if request.method == 'POST':
        action = request.POST.get('action', 'crear')

        if action == 'crear':
            username = request.POST.get('username', '').strip()
            email = request.POST.get('email', '').strip()
            password = request.POST.get('password', '')
            rol_id = request.POST.get('rol_id')

            if not (username and email and password and rol_id):
                messages.error(request, "Todos los campos son obligatorios para crear un empleado.")
                return redirect('lista_empleados')

            # --- CORRECCIÓN: límite de empleados según el plan de la empresa ---
            # Requiere el campo Plan.limite_empleados (ver nota aparte). Si el campo
            # no existe todavía o es None, no se aplica límite.
            plan_actual = getattr(getattr(request.empresa, 'suscripcion', None), 'plan', None)
            limite = getattr(plan_actual, 'limite_empleados', None)
            if limite is not None and empleados.count() >= limite:
                from django.utils.html import format_html
                upgrade_url = reverse('cuenta_suspendida')
                error_message = format_html(
                    'Alcanzaste el límite de {} empleados de tu plan actual. <a href="{}" class="alert-link">Mejora tu plan</a> para agregar más.',
                    limite,
                    upgrade_url
                )
                messages.error(request, error_message)
                return redirect('lista_empleados')

            try:
                validate_password(password)
            except ValidationError as e:
                messages.error(request, f"La contraseña no es segura: {' '.join(e.messages)}")
                return redirect('lista_empleados')

            # --- CORRECCIÓN: el cargo se valida contra request.empresa (ya estaba bien aquí) ---
            cargo_seleccionado = get_object_or_404(RolEmpresa, id=rol_id, empresa=request.empresa)

            try:
                with transaction.atomic():
                    # 1. Crear el usuario nativo de Django
                    user = User.objects.create_user(username=username, email=email, password=password)

                    # 2. Obtener o crear perfil de forma segura
                    profile, _ = UserProfile.objects.get_or_create(user=user)
                    profile.empresa = request.empresa
                    profile.rol = 'employee'
                    profile.cargo = cargo_seleccionado
                    profile.onboarding_completado = True  # Bypass de onboarding
                    # --- CORRECCIÓN: forzar cambio de contraseña en el primer login ---
                    # Requiere el campo UserProfile.debe_cambiar_password (ver nota aparte).
                    if hasattr(profile, 'debe_cambiar_password'):
                        profile.debe_cambiar_password = True
                    profile.save()

                    messages.success(request, f"Empleado {username} añadido exitosamente.")
            except IntegrityError:
                logger.warning("Empleado duplicado al crear (usuario %s)", username, exc_info=True)
                messages.error(request, "Ese usuario o correo ya existe")
            except Exception:
                logger.warning("No se pudo crear el empleado %s", username, exc_info=True)
                messages.error(request, "No se pudo crear el empleado. Inténtalo de nuevo.")

        elif action == 'toggle_estado':
            empleado_id = request.POST.get('empleado_id')
            perfil = get_object_or_404(UserProfile, id=empleado_id, empresa=request.empresa, rol='employee')
            user = perfil.user
            user.is_active = not user.is_active
            user.save()

            # --- CORRECCIÓN: si se desactiva, cerrar cualquier sesión activa del empleado ---
            if not user.is_active:
                cerrar_sesiones_de_usuario(user)

            estado_txt = "reactivado" if user.is_active else "suspendido"
            messages.success(request, f"El acceso del empleado '{user.username}' ha sido {estado_txt}.")

        elif action == 'eliminar':
            empleado_id = request.POST.get('empleado_id')
            perfil = get_object_or_404(UserProfile, id=empleado_id, empresa=request.empresa, rol='employee')
            username = perfil.user.username
            user = perfil.user

            # --- CORRECCIÓN: cerrar sesiones activas antes de eliminar ---
            cerrar_sesiones_de_usuario(user)
            user.delete()  # Elimina el usuario y su perfil en cascada
            messages.success(request, f"El empleado '{username}' ha sido eliminado definitivamente del sistema.")

        return redirect('lista_empleados')

    return render(request, 'empresas/empleados.html', {'empleados': empleados, 'roles': roles})


@login_required
def cuenta_suspendida(request):
    """Vista de bloqueo cuando la suscripción de la empresa expira o es suspendida"""

    perfil = getattr(request.user, 'profile', None)
    empresa = getattr(request, 'empresa', None)
    if not empresa and perfil:
        empresa = perfil.empresa

    # VALIDACIÓN DE REACTIVACIÓN INMEDIATA
    # Si el usuario recarga la página pero ya fue reactivado (pagó o el Admin lo renovó), lo sacamos de aquí.
    if empresa and empresa.activa:
        if hasattr(empresa, 'suscripcion') and empresa.suscripcion.dias_restantes() > 0:
            messages.success(request, "¡Tu cuenta ha sido reactivada exitosamente!")
            return redirect('dashboard_router')

    # Determinar el motivo de la suspensión (Prioridad a la administrativa)
    motivo = 'pago'
    if empresa and not empresa.activa:
        motivo = 'admin'

    config_saas = ConfiguracionSaaS.objects.first()

    context = {
        'motivo': motivo,
        'empresa': empresa,
        'config_pagos': config_saas,
        # None si la empresa nunca tuvo suscripción (la plantilla lo explica distinto).
        'suscripcion': SuscripcionEmpresa.objects.filter(empresa=empresa).select_related('plan').first() if empresa else None,
    }

    # Solo consultamos y enviamos los planes si el motivo es por pago y el usuario es dueño
    if motivo == 'pago' and perfil and perfil.rol == 'owner':
        planes_qs = Plan.objects.prefetch_related('modulos').order_by('precio_mensual')

        # Preparar datos para JS en el frontend
        planes_data = []
        for plan in planes_qs:
            planes_data.append({
                'id': plan.id,
                'nombre': plan.nombre,
                'descripcion': plan.descripcion,
                'precio_mensual': float(plan.precio_mensual),
                'precio_anual': float(plan.precio_anual),
                'modulos': [{'nombre': m.nombre, 'icono': m.icono} for m in plan.modulos.all()]
            })
        context['planes_data'] = planes_data  # va al JS con json_script (escapado)
        context['planes'] = planes_qs  # Mantener por retrocompatibilidad si es necesario

        # Estado del último comprobante de ESTA empresa (S11): en revisión o rechazado con su motivo.
        ultimo_pago = (
            ComprobantePagoSuscripcion.objects.filter(empresa=empresa).select_related('plan')
            .order_by('-creado_en', '-id').first()
        ) if empresa else None
        if ultimo_pago and ultimo_pago.estado == 'pendiente':
            context['pago_pendiente'] = ultimo_pago
        elif ultimo_pago and ultimo_pago.estado == 'rechazado':
            context['pago_rechazado'] = ultimo_pago

    return render(request, 'empresas/suspendida.html', context)


@login_required
@requiere_modulo('tienda', accion='editar')
def configuracion_tienda(request):
    """Editor visual: colores, logo, textos de portada y mensaje promocional de la tienda pública.

    Los datos de contacto van en `datos_tienda` y el nombre del negocio solo en Perfil (pulido T1, S1).
    """
    empresa = request.empresa
    if request.method == 'POST':
        # Primero el color: si es inválido no se toca ni se guarda nada de este envío.
        color = (request.POST.get('color_primario') or '').strip().upper() or COLOR_MARCA_POR_DEFECTO
        if not es_color_hex(color):
            messages.error(request, MENSAJE_COLOR_INVALIDO)
            return redirect('configuracion_tienda')
        # Fondo, cabecera y texto: misma regla. Vacío o ausente = el valor por defecto de ese campo.
        otros_colores = {}
        for campo, de_que in (('color_fondo', 'del fondo'), ('color_cabecera', 'de la cabecera'), ('color_texto', 'del texto')):
            defecto = Empresa._meta.get_field(campo).default.upper()
            valor = (request.POST.get(campo) or '').strip().upper() or defecto
            if not es_color_hex(valor):
                messages.error(request, mensaje_color_invalido(de_que))
                return redirect('configuracion_tienda')
            otros_colores[campo] = valor
        # Nombre, WhatsApp, redes y sitio web ya no se editan aquí (Perfil y «Datos de la tienda»).
        empresa.landing_titulo = request.POST.get('landing_titulo', '').strip()
        empresa.landing_descripcion = request.POST.get('landing_descripcion', '').strip()
        empresa.mensaje_promocional = request.POST.get('mensaje_promocional', '').strip()
        empresa.color_primario = color
        for campo, valor in otros_colores.items():
            setattr(empresa, campo, valor)

        if 'logo' in request.FILES:
            logo = request.FILES['logo']
            try:
                extension = validar_imagen(logo)
            except ValidationError as error:
                messages.error(request, error.messages[0])
                return redirect('configuracion_tienda')
            empresa.logo = renombrar_con_extension(logo, extension)
        empresa.save()

        messages.success(request, 'Configuración de la tienda actualizada con éxito.')
        return redirect('configuracion_tienda')

    return render(request, 'empresas/configuracion_tienda.html', {'empresa': empresa})


@login_required
@requiere_modulo('tienda', accion='editar')
def datos_tienda(request):
    """Pulido T1 (S1): WhatsApp, redes y sitio web de la tienda. La empresa sale de la petición, nunca del POST."""
    empresa = request.empresa
    if request.method == 'POST':
        form = DatosTiendaForm(request.POST, instance=empresa)
        if form.is_valid():
            form.save()
            messages.success(request, 'Datos de la tienda guardados.')
        else:
            # Errores como toasts, sin repetir el mismo mensaje.
            for mensaje in dict.fromkeys(m for errores in form.errors.values() for m in errores):
                messages.error(request, mensaje)
        return redirect('datos_tienda')
    return render(request, 'empresas/datos_tienda.html', {'empresa': empresa, 'form': DatosTiendaForm(instance=empresa)})


@login_required
@requiere_rol_dueño
@require_safe
def configuracion_inicial(request):
    """Asistente de configuración: qué le falta a la tienda, solo para el dueño y solo de su empresa (S4)."""
    if es_superadmin(request.user):
        return redirect('dashboard_saas')
    if not request.empresa:
        return redirect('onboarding')
    return render(request, 'empresas/configuracion_inicial.html', {
        'empresa': request.empresa,
        'configuracion': estado_configuracion(request.empresa),
    })


def _empresa_de_la_sesion(request):
    """La empresa sale SIEMPRE de la sesión (S9). Sin empresa (p. ej. superadmin) no hay nada que gestionar."""
    if not request.empresa:
        raise Http404("No hay una empresa activa.")
    return request.empresa


def _cuenta_de_mi_empresa(request, pk):
    """Cuenta por id, solo si es de mi empresa: la de otra responde 404 como si no existiera (S9)."""
    return get_object_or_404(CuentaBancaria, pk=pk, empresa=_empresa_de_la_sesion(request))


@login_required
@requiere_modulo('tienda', accion='editar')
def horarios_tienda(request):
    """Horarios de atención de la tienda (tienda T1, S1): solo dentro del módulo Tienda online.

    La empresa sale de la petición, nunca del POST. Lo pueden editar el dueño y los empleados
    cuyo cargo tenga permiso de editar la tienda; sin el módulo en el plan, nadie entra.
    """
    empresa = request.empresa
    if request.method == 'POST':
        form = HorariosSemanaForm(empresa, request.POST)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                # Solo al GUARDAR cuenta el paso «Horario» de la guía; abrir la pantalla no lo marca.
                AjustesTienda.de(empresa).confirmar_horario()
            messages.success(request, 'Horarios de atención guardados.')
            return redirect('horarios_tienda')
        messages.error(request, 'Revisa los horarios: hay días con datos incorrectos.')
    else:
        form = HorariosSemanaForm(empresa)
    return render(request, 'empresas/horarios_tienda.html', {'empresa': empresa, 'horarios_form': form})


def _decimal_o_none(texto):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal((texto or '').strip().replace(',', '.'))
    except InvalidOperation:
        return None


@login_required
@requiere_modulo('tienda', accion='editar')
def diseno_tienda(request):
    """Tienda T7 (S10, S11): diseño de la tienda online, solo dentro del módulo Tienda online."""
    empresa = request.empresa
    ajustes = AjustesTienda.de(empresa)
    form = DisenoTiendaForm(request.POST or None, instance=ajustes)
    if request.method == 'POST':
        if form.is_valid():
            form.save()
            messages.success(request, 'Diseño de la tienda guardado.')
            if form.cleaned_data.get('dominio_personalizado'):
                messages.info(request, 'El dominio propio todavía no está activo: tu tienda sigue en su dirección actual.')
            return redirect('diseno_tienda')
        messages.error(request, 'Revisa los datos marcados.')
    return render(request, 'empresas/diseno_tienda.html', {'empresa': empresa, 'form': form})


@login_required
@requiere_modulo('tienda', accion='editar')
def entrega_tienda(request):
    """Entrega de la tienda online (tienda T3, S6): retiro/domicilio, cuenta obligatoria y zonas con tarifa.

    Todo dentro del módulo Tienda online; la empresa sale de la petición y cada zona se busca en ella.
    """
    empresa = request.empresa
    ajustes = AjustesTienda.de(empresa)
    if request.method == 'POST':
        accion = request.POST.get('accion')
        if accion == 'ajustes':
            ajustes.retiro_activo = 'retiro_activo' in request.POST
            ajustes.domicilio_activo = 'domicilio_activo' in request.POST
            ajustes.exige_cuenta = 'exige_cuenta' in request.POST
            try:
                ajustes.full_clean()
            except ValidationError as error:
                messages.error(request, ' '.join(error.messages))
            else:
                ajustes.save()
                messages.success(request, 'Opciones de entrega guardadas.')
        elif accion == 'zona':
            nombre = request.POST.get('nombre', '').strip()[:80]
            costo = _decimal_o_none(request.POST.get('costo'))
            if not nombre:
                messages.error(request, 'Escribe el nombre de la zona.')
            elif costo is None:
                messages.error(request, 'Escribe la tarifa con números, por ejemplo 2.50.')
            elif costo < 0:
                messages.error(request, 'La tarifa no puede ser negativa.')
            elif ZonaEnvio.objects.filter(empresa=empresa, nombre__iexact=nombre).exists():
                messages.error(request, 'Ya tienes una zona con ese nombre.')
            else:
                ZonaEnvio.objects.create(empresa=empresa, nombre=nombre, costo=costo.quantize(Decimal('0.01')),
                                         orden=ZonaEnvio.objects.filter(empresa=empresa).count())
                messages.success(request, f'Zona «{nombre}» agregada.')
        elif accion in ('alternar_zona', 'quitar_zona'):
            zona = ZonaEnvio.objects.filter(empresa=empresa, pk=request.POST.get('zona') or 0).first()
            if zona is None:
                messages.error(request, 'Esa zona no existe.')
            elif accion == 'alternar_zona':
                zona.activa = not zona.activa
                zona.save(update_fields=['activa'])
                messages.success(request, f'Zona «{zona.nombre}» {"activada" if zona.activa else "pausada"}.')
            else:
                zona.delete()
                messages.success(request, f'Zona «{zona.nombre}» eliminada.')
        return redirect('entrega_tienda')
    zonas = ZonaEnvio.objects.filter(empresa=empresa)
    # La tienda siempre ofrece pagar por transferencia: sin cuentas activas el cliente no sabría dónde pagar.
    sin_cuentas = not CuentaBancaria.activas_de(empresa).exists()
    return render(request, 'empresas/entrega_tienda.html', {
        'empresa': empresa, 'ajustes': ajustes, 'zonas': zonas, 'sin_cuentas_activas': sin_cuentas})


@login_required
@requiere_modulo('tienda', accion='editar')
def cuentas_bancarias(request):
    """Lista las cuentas del negocio y agrega una nueva (S5). También guarda o quita el QR de pago (T1e)."""
    empresa = _empresa_de_la_sesion(request)
    if request.method == 'POST' and request.POST.get('accion') in ('guardar_qr', 'quitar_qr'):
        return _guardar_qr_pago(request, empresa)
    form = CuentaBancariaForm(request.POST or None)
    if request.method == 'POST':
        form.instance.empresa = empresa
        if form.is_valid():
            form.save()
            messages.success(request, 'Cuenta bancaria agregada.')
            return redirect('cuentas_bancarias')
    cuentas = CuentaBancaria.objects.filter(empresa=empresa)
    return render(request, 'empresas/cuentas_bancarias.html', {
        'empresa': empresa, 'cuentas': cuentas, 'form': form, 'editando': None,
        'qr_pago': AjustesTienda.de(empresa).qr_pago,
    })


def _guardar_qr_pago(request, empresa):
    """Sube, reemplaza o quita el QR de pago de ESTA empresa (opcional; misma validación de imagen que el logo)."""
    ajustes = AjustesTienda.de(empresa)
    anterior = ajustes.qr_pago.name if ajustes.qr_pago else ''
    almacen = ajustes.qr_pago.storage
    if request.POST.get('accion') == 'quitar_qr':
        if anterior:
            ajustes.qr_pago = None
            ajustes.save(update_fields=['qr_pago', 'actualizado_en'])
            almacen.delete(anterior)
        messages.success(request, 'QR de pago quitado.')
        return redirect('cuentas_bancarias')
    archivo = request.FILES.get('qr_pago')
    if archivo is None:
        messages.error(request, 'Elige la imagen de tu QR de pago.')
        return redirect('cuentas_bancarias')
    try:
        extension = validar_imagen(archivo, permitidas=('jpg', 'png', 'webp'))
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect('cuentas_bancarias')
    ajustes.qr_pago = renombrar_con_extension(archivo, extension)
    ajustes.save(update_fields=['qr_pago', 'actualizado_en'])
    if anterior and anterior != ajustes.qr_pago.name:
        almacen.delete(anterior)
    messages.success(request, 'QR de pago guardado.')
    return redirect('cuentas_bancarias')


@login_required
@requiere_modulo('tienda', accion='editar')
def cuenta_bancaria_editar(request, pk):
    empresa = _empresa_de_la_sesion(request)
    cuenta = _cuenta_de_mi_empresa(request, pk)
    form = CuentaBancariaForm(request.POST or None, instance=cuenta)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Cuenta bancaria actualizada.')
        return redirect('cuentas_bancarias')
    cuentas = CuentaBancaria.objects.filter(empresa=empresa)
    return render(request, 'empresas/cuentas_bancarias.html', {
        'empresa': empresa, 'cuentas': cuentas, 'form': form, 'editando': cuenta,
        'qr_pago': AjustesTienda.de(empresa).qr_pago,
    })


@login_required
@requiere_modulo('tienda', accion='editar')
@require_POST
def cuenta_bancaria_alternar(request, pk):
    cuenta = _cuenta_de_mi_empresa(request, pk)
    cuenta.activa = not cuenta.activa
    cuenta.save(update_fields=['activa'])
    messages.success(request, 'Cuenta bancaria activada.' if cuenta.activa else 'Cuenta bancaria desactivada.')
    return redirect('cuentas_bancarias')


@login_required
@requiere_modulo('tienda', accion='editar')
@require_POST
def cuenta_bancaria_eliminar(request, pk):
    _cuenta_de_mi_empresa(request, pk).delete()
    messages.success(request, 'Cuenta bancaria eliminada.')
    return redirect('cuentas_bancarias')


@login_required
def crear_ticket(request):
    """Vista para que el cliente (Dueño) envíe un ticket desde el modal de soporte"""
    if request.method == 'POST':
        asunto = request.POST.get('asunto', '').strip()
        categoria = request.POST.get('categoria')
        mensaje_texto = request.POST.get('mensaje', '').strip()
        adjunto = request.FILES.get('adjunto')

        # VALIDACIÓN CRÍTICA: Asunto y Mensaje Obligatorios en el Backend
        if not asunto or not mensaje_texto:
            messages.error(request, "El asunto y el mensaje son obligatorios para crear un ticket.")
            return redirect(request.META.get('HTTP_REFERER', 'home'))

        # El adjunto debe ser una imagen (JPG, PNG, WEBP) o un PDF reales, de tamaño razonable.
        if adjunto:
            try:
                validar_adjunto_ticket(adjunto)
            except ValidationError as error:
                messages.error(request, error.messages[0])
                return redirect(request.META.get('HTTP_REFERER', 'home'))

        # CORRECCIÓN: antes se hacía getattr(request.user.profile, 'empresa', None)
        # como valor por defecto de un getattr — pero el default se evalúa SIEMPRE,
        # así que request.user.profile crasheaba de inmediato para un superadmin
        # (que no tiene UserProfile). Ahora se resuelve el perfil por separado, sin
        # asumir que existe.
        perfil_usuario = getattr(request.user, 'profile', None)
        empresa = getattr(request, 'empresa', None) or getattr(perfil_usuario, 'empresa', None)

        if not empresa:
            messages.error(request, "No tienes una empresa asociada para crear tickets.")
            return redirect(request.META.get('HTTP_REFERER', 'home'))

        with transaction.atomic():
            ticket = Ticket.objects.create(
                empresa=empresa, usuario=request.user, asunto=asunto,
                categoria=categoria, prioridad='media', estado='abierto'
            )
            MensajeTicket.objects.create(
                ticket=ticket, remitente=request.user, mensaje=mensaje_texto, adjunto=adjunto, es_staff=False
            )

        # Hilo en segundo plano para no bloquear al usuario
        def enviar_email_ticket_async():
            try:
                app_name = cache.get('saas_app_name', 'Tiendita SaaS')

                # 1. Notificar al cliente
                cliente_html = render_to_string('emails/ticket_creado_cliente.html', {
                    'app_name': app_name, 'usuario': request.user.username,
                    'ticket_id': ticket.id, 'asunto': asunto,
                    'categoria': ticket.get_categoria_display(), 'mensaje': mensaje_texto
                })
                enviar_correo_saas(
                    f"Ticket #{ticket.id} Recibido",
                    f"Hemos recibido tu ticket: {asunto}\n\nDetalle: {mensaje_texto}",
                    [request.user.email],
                    html_message=cliente_html,
                    fail_silently=True,
                )

                # 2. Notificar al Admin del SaaS
                config = ConfiguracionSaaS.objects.first()
                admin_email = config.support_email if config and config.support_email else getattr(settings, 'DEFAULT_FROM_EMAIL', 'soporte@tiendita.com')
                admin_html = render_to_string('emails/ticket_creado_admin.html', {
                    'empresa': empresa.nombre, 'ticket_id': ticket.id, 'asunto': asunto,
                    'usuario': request.user.username, 'mensaje': mensaje_texto
                })
                enviar_correo_saas(
                    "⚠️ Nuevo Ticket de Soporte",
                    f"Ticket de {empresa.nombre}",
                    [admin_email],
                    html_message=admin_html,
                    fail_silently=True,
                )
            except Exception as e:
                print(f"Error enviando correos de ticket: {e}")

        threading.Thread(target=enviar_email_ticket_async).start()

        messages.success(request, "Ticket enviado exitosamente. Revisa el comprobante con los detalles a tu correo electrónico.")
    return redirect(request.META.get('HTTP_REFERER', 'home'))


METODOS_COMPROBANTE = dict(ComprobantePagoSuscripcion.METODO_CHOICES)
MENSAJE_COMPROBANTE_TIPO = "El comprobante debe ser una imagen o PDF (JPG, PNG, WEBP, GIF o PDF)."
MENSAJE_COMPROBANTE_TAMANO = f"El comprobante pesa demasiado: el máximo es {MAX_TAMANO_COMPROBANTE // (1024 * 1024)} MB."
MENSAJE_DATOS_INVALIDOS = "Elige un plan y si es mensual o anual antes de enviar el comprobante."


def _tipo_de_comprobante_o_error(archivo):
    """(tipo real, None) si el archivo es una imagen o PDF razonable; (None, mensaje en español) si no.

    El tipo sale de los primeros bytes y debe coincidir con la extensión: un .pdf con bytes de
    PNG o un .png con texto se rechazan.
    """
    if archivo.size > MAX_TAMANO_COMPROBANTE:
        return None, MENSAJE_COMPROBANTE_TAMANO
    archivo.seek(0)
    cabecera = archivo.read(12)
    archivo.seek(0)
    tipo = tipo_real_de_comprobante(cabecera)
    extension = os.path.splitext(archivo.name or '')[1].lower()
    if tipo is None or TIPO_POR_EXTENSION_COMPROBANTE.get(extension) != tipo:
        return None, MENSAJE_COMPROBANTE_TIPO
    return tipo, None


def _sha256_de(archivo):
    resumen = hashlib.sha256()
    for trozo in archivo.chunks():
        resumen.update(trozo)
    archivo.seek(0)
    return resumen.hexdigest()


@login_required
@requiere_rol_dueño
def reportar_pago_transferencia(request):
    """El dueño sube el comprobante de su pago de la suscripción, por transferencia o por tarjeta (S11).

    Las dos formas de pago se hacen fuera de DanStore. Crea un `ComprobantePagoSuscripcion`
    pendiente y, como siempre, el ticket de soporte con su mensaje. Datos faltantes o inválidos
    dan un mensaje en español y no crean nada (ni registro ni archivo).
    """
    if request.method != 'POST':
        return redirect('cuenta_suspendida')

    def rechazar(texto):
        messages.error(request, texto)
        return redirect('cuenta_suspendida')

    # Un superadmin pasa el decorador pero no tiene empresa: no puede reportar pagos.
    empresa = request.empresa
    if empresa is None:
        messages.error(request, "Tu usuario no pertenece a ninguna empresa, así que no puede reportar pagos.")
        return redirect('dashboard_router')
    if _suscripcion_cancelada(empresa):
        messages.error(request, SuscripcionEmpresa.MENSAJE_CANCELADA)
        return redirect('cuenta_suspendida')

    metodo = request.POST.get('metodo', 'transferencia')
    if metodo not in METODOS_COMPROBANTE:
        return rechazar("Elige cómo pagaste: transferencia o tarjeta.")

    plan_id = request.POST.get('plan_id', '').strip()
    tipo_plan = request.POST.get('tipo_plan')
    archivo = request.FILES.get('comprobante')
    if not plan_id or not archivo:
        return rechazar(f"Debe seleccionar un plan y adjuntar el comprobante de {metodo}.")

    # B1 (S10): plan o tipo inválidos se rechazan con un mensaje, sin 500 y sin ticket.
    # Un plan_id gigante no cabe en el entero de la base: se trata como plan inexistente.
    try:
        plan_numero = int(plan_id)
    except ValueError:
        plan_numero = 0
    plan = Plan.objects.filter(id=plan_numero).first() if 0 < plan_numero < 2 ** 31 else None
    if plan is None or tipo_plan not in ('mensual', 'anual'):
        return rechazar(MENSAJE_DATOS_INVALIDOS)
    # Lote 3b (S1): una anual vigente no se paga como mensual; se avisa antes de subir el archivo.
    suscripcion_actual = SuscripcionEmpresa.objects.filter(empresa=empresa).first()
    if suscripcion_actual is not None and suscripcion_actual.error_tipo_para(tipo_plan):
        return rechazar(SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL)

    tipo_contenido, error_archivo = _tipo_de_comprobante_o_error(archivo)
    if error_archivo:
        return rechazar(error_archivo)

    titular = request.POST.get('titular_cuenta', '').strip()[:150] or 'No especificado'
    cedula = request.POST.get('cedula_cuenta', '').strip()[:20] or 'No especificado'
    monto = plan.precio_anual if tipo_plan == 'anual' else plan.precio_mensual
    sha256 = _sha256_de(archivo)

    with transaction.atomic():
        asunto = f"COMPROBANTE DE PAGO{' (TARJETA)' if metodo == 'tarjeta' else ''}: {empresa.nombre} - Plan {plan.nombre} ({tipo_plan.upper()})"
        ticket = Ticket.objects.create(
            empresa=empresa, usuario=request.user, asunto=asunto[:200],
            categoria='facturacion', prioridad='alta', estado='abierto'
        )
        pago = ComprobantePagoSuscripcion.objects.create(
            metodo=metodo, empresa=empresa, plan=plan, tipo_plan=tipo_plan, monto=monto,
            titular=titular, cedula=cedula, comprobante=archivo,
            nombre_original=(archivo.name or '')[:255], tipo_contenido=tipo_contenido,
            tamano=archivo.size, sha256=sha256, creado_por=request.user, ticket=ticket,
        )
        if metodo == 'tarjeta':
            mensaje = (
                f"He realizado el pago con tarjeta (fuera de DanStore) para renovar la suscripción al Plan "
                f"{plan.nombre} ({tipo_plan}).\n\nDatos del pago:\n- Titular de la tarjeta: {titular}\n"
                f"- CI/RUC: {cedula}\n\nAdjunto el comprobante."
            )
        else:
            mensaje = (
                f"He realizado el pago mediante transferencia bancaria para renovar la suscripción al Plan "
                f"{plan.nombre} ({tipo_plan}).\n\nDatos de la transferencia:\n- Titular de la cuenta: {titular}\n"
                f"- CI/RUC: {cedula}\n\nAdjunto el comprobante."
            )
        # Mismo archivo ya guardado: el ticket lo referencia, no se sube dos veces.
        MensajeTicket.objects.create(
            ticket=ticket, remitente=request.user, mensaje=mensaje, adjunto=pago.comprobante.name, es_staff=False,
        )

    messages.success(request, "¡Comprobante enviado! El administrador revisará tu pago y activará tu cuenta en breve.")
    return redirect('cuenta_suspendida')


# Pasarelas que procesar_pago_saas sabe cobrar; cada una tiene su interruptor en ConfiguracionSaaS.
PASARELAS_CON_INTERRUPTOR = ('stripe', 'paypal', 'payphone', 'mercadopago', 'coinbase', 'razorpay')


def _suscripcion_cancelada(empresa):
    """Lote 3b (S2): una suscripción cancelada no se vuelve a pagar desde la pantalla del dueño."""
    return bool(empresa) and SuscripcionEmpresa.objects.filter(empresa=empresa, cancelada_en__isnull=False).exists()


@login_required
@requiere_rol_dueño
def procesar_pago_saas(request, metodo, plan_id, tipo_plan):
    """Genera los links de pago (Checkout Sessions) para renovar planes"""

    if _suscripcion_cancelada(request.empresa):
        messages.error(request, SuscripcionEmpresa.MENSAJE_CANCELADA)
        return redirect('cuenta_suspendida')

    # 1. Validar el plan
    plan = get_object_or_404(Plan, id=plan_id)

    # Determinar el precio y nombre exacto a cobrar basado en si es mensual o anual
    if tipo_plan == 'anual':
        precio_cobrar = plan.precio_anual
        nombre_plan_str = f"Suscripción Anual - {plan.nombre}"
    else:
        tipo_plan = 'mensual'  # Fallback seguro
        precio_cobrar = plan.precio_mensual
        nombre_plan_str = f"Suscripción Mensual - {plan.nombre}"

    # Lote 3b (S1): no se cobra un mensual que no se podría aplicar a una anual vigente.
    suscripcion_actual = SuscripcionEmpresa.objects.filter(empresa=request.empresa).first()
    if suscripcion_actual is not None and suscripcion_actual.error_tipo_para(tipo_plan):
        messages.error(request, SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL)
        return redirect('cuenta_suspendida')

    if precio_cobrar <= 0:
        messages.error(request, f"El plan {plan.nombre} no tiene configurado un precio {tipo_plan} válido.")
        return redirect('cuenta_suspendida')

    # 2. Definir URLs absolutas de retorno para cuando el usuario termine de pagar
    url_exito = request.build_absolute_uri(reverse('pago_exitoso', args=[plan.id, tipo_plan]))
    url_cancelado = request.build_absolute_uri(reverse('cuenta_suspendida'))

    # 3. Obtener credenciales desde la base de datos
    config_saas = ConfiguracionSaaS.objects.first()
    if not config_saas:
        messages.error(request, "Las pasarelas de pago no están configuradas en el sistema SaaS.")
        return redirect('cuenta_suspendida')

    # 3.9.15: la pantalla de pago oculta las pasarelas apagadas, pero esta URL se puede escribir
    # a mano. Una pasarela con su interruptor `<metodo>_active` apagado no crea checkout ni pago.
    if metodo in PASARELAS_CON_INTERRUPTOR and not getattr(config_saas, f'{metodo}_active', False):
        messages.error(request, "Ese método de pago no está disponible por ahora. Elige otro.")
        return redirect('cuenta_suspendida')

    # T8 (S9): el pago queda pendiente con la referencia del checkout; al volver,
    # `pago_exitoso` lo verifica con la pasarela antes de renovar.
    pago = PagoSuscripcion(empresa=request.empresa, plan=plan, tipo_plan=tipo_plan,
                           pasarela=metodo, monto=precio_cobrar)
    url_retorno = f"{url_exito}?pasarela={metodo}"

    def registrar_pago(referencia):
        if not referencia:
            raise Exception("La pasarela no devolvió la referencia del pago.")
        pago.referencia = str(referencia)
        pago.save()

    try:
        # ==========================================
        # PASARELA 1: STRIPE
        # ==========================================
        if metodo == 'stripe':
            if not config_saas.stripe_secret_key:
                raise Exception("La llave de Stripe no ha sido configurada por el administrador.")
            stripe.api_key = config_saas.stripe_secret_key

            session = stripe.checkout.Session.create(
                payment_method_types=['card'],
                line_items=[{
                    'price_data': {
                        'currency': 'usd',
                        'product_data': {'name': nombre_plan_str},
                        'unit_amount': int(precio_cobrar * 100),  # Stripe cobra en centavos
                    },
                    'quantity': 1,
                }],
                mode='payment',
                client_reference_id=str(pago.codigo),
                # Stripe reemplaza {CHECKOUT_SESSION_ID} por el id de la sesión.
                success_url=f"{url_retorno}&session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=url_cancelado,
            )
            registrar_pago(session.id)
            return redirect(session.url)

        # ==========================================
        # PASARELA 2: PAYPAL
        # ==========================================
        elif metodo == 'paypal':
            if not config_saas.paypal_client_id or not config_saas.paypal_secret_key:
                raise Exception("Las credenciales de PayPal no han sido configuradas.")
            client_id = config_saas.paypal_client_id
            client_secret = config_saas.paypal_secret_key
            environment = SandboxEnvironment(client_id=client_id, client_secret=client_secret)
            client = PayPalHttpClient(environment)

            request_paypal = OrdersCreateRequest()
            request_paypal.prefer('return=representation')
            request_paypal.request_body({
                "intent": "CAPTURE",
                "purchase_units": [{
                    "amount": {"currency_code": "USD", "value": str(precio_cobrar)},
                    "custom_id": str(pago.codigo),
                }],
                "application_context": {
                    "return_url": url_retorno,
                    "cancel_url": url_cancelado
                }
            })

            response = client.execute(request_paypal)
            registrar_pago(response.result.id)
            for link in response.result.links:
                if link.rel == "approve":
                    return redirect(link.href)

        # ==========================================
        # PASARELA 3: PAYPHONE (Ecuador/Latam)
        # ==========================================
        elif metodo == 'payphone':
            if not config_saas.payphone_token:
                raise Exception("El token de PayPhone no ha sido configurado.")
            payphone_token = config_saas.payphone_token
            headers = {
                'Authorization': f'Bearer {payphone_token}',
                'Content-Type': 'application/json'
            }

            data = {
                "amount": int(precio_cobrar * 100),
                "amountWithoutTax": int(precio_cobrar * 100),
                # Referencia única por pago (PayPhone no acepta repetidas).
                "clientTransactionId": str(pago.codigo),
                "currency": "USD",
                "responseUrl": url_exito,
                "cancellationUrl": url_cancelado
            }

            response = requests.post('https://pay.payphonetodoesposible.com/api/button/Prepare', headers=headers, json=data, timeout=pagos.TIMEOUT_SEGUNDOS)

            if response.status_code == 200:
                registrar_pago(response.json().get('paymentId'))
                return redirect(response.json().get('paymentUrl'))
            else:
                raise Exception("Error de comunicación con PayPhone")

        # ==========================================
        # PASARELA 4: MERCADOPAGO
        # ==========================================
        elif metodo == 'mercadopago':
            if not getattr(config_saas, 'mercadopago_token', None):
                raise Exception("El token de MercadoPago no ha sido configurado.")

            headers = {
                'Authorization': f"Bearer {config_saas.mercadopago_token}",
                'Content-Type': 'application/json'
            }
            data = {
                "items": [{
                    "title": nombre_plan_str,
                    "quantity": 1,
                    "unit_price": float(precio_cobrar),
                    # Sin moneda, Mercado Pago cobra en la de la cuenta y el pago no se
                    # podría verificar contra el monto en USD.
                    "currency_id": "USD",
                }],
                "back_urls": {
                    "success": url_retorno,
                    "failure": url_cancelado,
                    "pending": url_cancelado
                },
                "auto_return": "approved",
                "external_reference": str(pago.codigo),
            }
            response = requests.post("https://api.mercadopago.com/checkout/preferences", headers=headers, json=data, timeout=pagos.TIMEOUT_SEGUNDOS)
            if response.status_code in [200, 201]:
                registrar_pago(response.json().get('id'))
                return redirect(response.json().get('init_point'))
            else:
                raise Exception("Error de comunicación con MercadoPago")

        # ==========================================
        # PASARELA 5: COINBASE COMMERCE (CRIPTO)
        # ==========================================
        elif metodo == 'coinbase':
            if not getattr(config_saas, 'coinbase_api_key', None):
                raise Exception("La API Key de Coinbase no ha sido configurada.")

            headers = {
                'X-CC-Api-Key': config_saas.coinbase_api_key,
                'X-CC-Version': '2018-03-22',
                'Content-Type': 'application/json'
            }
            data = {
                "name": nombre_plan_str,
                "description": f"Renovación de {nombre_plan_str}",
                "local_price": {
                    "amount": str(precio_cobrar),
                    "currency": "USD"
                },
                "pricing_type": "fixed_price",
                "redirect_url": url_exito,
                "cancel_url": url_cancelado,
                "metadata": {"codigo": str(pago.codigo)},
            }
            response = requests.post('https://api.commerce.coinbase.com/charges', headers=headers, json=data, timeout=pagos.TIMEOUT_SEGUNDOS)
            if response.status_code == 201:
                cargo = response.json()['data']
                registrar_pago(cargo.get('id'))
                return redirect(cargo['hosted_url'])
            else:
                raise Exception("Error de comunicación con Coinbase Commerce")

        # ==========================================
        # PASARELA 6: RAZORPAY
        # ==========================================
        elif metodo == 'razorpay':
            if not getattr(config_saas, 'razorpay_key_id', None) or not getattr(config_saas, 'razorpay_key_secret', None):
                raise Exception("Las credenciales de Razorpay no han sido configuradas.")

            auth = (config_saas.razorpay_key_id, config_saas.razorpay_key_secret)
            data = {
                "amount": int(precio_cobrar * 100),
                "currency": "USD",
                # Razorpay exige un reference_id distinto por link.
                "reference_id": str(pago.codigo),
                "description": nombre_plan_str,
                "callback_url": url_retorno,
                "callback_method": "get"
            }
            response = requests.post("https://api.razorpay.com/v1/payment_links", auth=auth, json=data, timeout=pagos.TIMEOUT_SEGUNDOS)
            if response.status_code == 200:
                registrar_pago(response.json().get('id'))
                return redirect(response.json().get('short_url'))
            else:
                raise Exception("Error de comunicación con Razorpay")

    except Exception as e:
        # El detalle (a veces en inglés y con datos internos de la pasarela) va al log.
        logger.warning("Error al crear el checkout con %s: %s", metodo, e)
        messages.error(request, f"No pudimos conectar con {metodo.title()}. Intenta de nuevo o elige otro método de pago.")
        return redirect('cuenta_suspendida')

    messages.error(request, "Método de pago no válido.")
    return redirect('cuenta_suspendida')


def _destino_tras_pago(empresa):
    empresa = Empresa.objects.get(pk=empresa.pk)  # la suscripción pudo cambiar
    return redirect('dashboard_router' if empresa.acceso_activo else 'cuenta_suspendida')


def _confirmar_pago_con_pasarela(request, empresa, plan, tipo_plan):
    """Verifica el pago con la pasarela y renueva (T8, S9).

    Devuelve la respuesta si el pago se aplicó (o ya estaba aplicado); `None` si no hay un
    pago verificable, y entonces `pago_exitoso` sigue como en T7 (pendiente, sin renovar).
    """
    pasarela = request.GET.get('pasarela', '')
    referencia = pagos.referencia_en_retorno(pasarela, request.GET)
    if not referencia:
        return None
    # La empresa, el plan y el tipo salen de la sesión y de la URL, pero el pago tiene que
    # coincidir con los tres: una referencia ajena o de otro plan no se verifica.
    pago = PagoSuscripcion.objects.filter(
        empresa=empresa, plan=plan, tipo_plan=tipo_plan, pasarela=pasarela, referencia=referencia,
    ).first()
    if pago is None:
        logger.warning("Retorno de pago sin pago pendiente: empresa_id=%s pasarela=%r referencia=%r",
                       empresa.id, pasarela, referencia)
        return None
    if pago.estado == 'confirmado':
        messages.info(request, "Este pago ya se aplicó a tu suscripción.")
        return _destino_tras_pago(empresa)

    try:
        resultado = pagos.verificar(pago, ConfiguracionSaaS.objects.first(), request.GET)
    except pagos.PagoNoVerificable as error:
        logger.warning("No se pudo verificar el pago %s con %s: %s", pago.codigo, pasarela, error)
        return None
    if not resultado.aprobado:
        logger.warning("Pago %s no aprobado por %s: %s", pago.codigo, pasarela, resultado.motivo)
        return None

    with transaction.atomic():
        # Bloqueo del pago: dos retornos simultáneos no renuevan dos veces.
        pago = PagoSuscripcion.objects.select_for_update().get(pk=pago.pk)
        if pago.estado == 'confirmado':
            messages.info(request, "Este pago ya se aplicó a tu suscripción.")
            return _destino_tras_pago(empresa)
        # Lote 3b: la suscripción se bloquea ANTES de revisarla (una cancelación concurrente no se cuela, D3).
        bloqueada = SuscripcionEmpresa.objects.select_for_update().filter(empresa=empresa).first()
        if bloqueada is not None and bloqueada.esta_cancelada:
            # S2: cancelada = no se renueva; el pago queda pendiente para que soporte lo resuelva.
            messages.error(request, SuscripcionEmpresa.MENSAJE_CANCELADA)
            return _destino_tras_pago(empresa)
        if bloqueada is not None and bloqueada.error_tipo_para(pago.tipo_plan):
            messages.error(request, SuscripcionEmpresa.MENSAJE_ANUAL_A_MENSUAL)
            return _destino_tras_pago(empresa)
        pago.estado = 'confirmado'
        pago.id_pago = resultado.id_pago
        pago.confirmado_en = timezone.now()
        try:
            with transaction.atomic():
                pago.save(update_fields=['estado', 'id_pago', 'confirmado_en'])
        except IntegrityError:
            logger.error("El id de pago %s de %s ya se usó en otro pago", resultado.id_pago, pasarela)
            messages.error(request, "Este pago ya se usó para otra renovación. Si crees que es un error, contacta a soporte.")
            return _destino_tras_pago(empresa)

        suscripcion = SuscripcionEmpresa.objects.select_for_update().filter(empresa=empresa).first()
        if suscripcion is None:
            suscripcion = SuscripcionEmpresa(empresa=empresa, plan=pago.plan, tipo_plan=pago.tipo_plan)
            suscripcion.iniciar_periodo()
            suscripcion.save()
        else:
            suscripcion.renovar(plan=pago.plan, tipo_plan=pago.tipo_plan)

    logger.info("Pago %s confirmado con %s (id %s): suscripción de empresa_id=%s hasta %s",
                pago.codigo, pasarela, pago.id_pago, empresa.id, suscripcion.fecha_vencimiento)
    vence = timezone.localtime(suscripcion.fecha_vencimiento).strftime('%d/%m/%Y')
    mensaje = f"¡Pago confirmado! Tu plan {pago.plan.nombre} quedó renovado hasta el {vence}."
    if not Empresa.objects.filter(pk=empresa.pk, activa=True).exists():
        # El pago no levanta una baja hecha por el superadmin (S7).
        mensaje += " Pero tu empresa está desactivada: contacta a soporte para reactivarla."
    messages.success(request, mensaje)
    return _destino_tras_pago(empresa)


@login_required
@requiere_rol_dueño
def pago_exitoso(request, plan_id, tipo_plan):
    """Retorno de la pasarela tras el pago.

    Es un GET que cualquier dueño puede abrir sin haber pagado, así que la URL nunca
    alcanza para renovar. Si trae la referencia de un pago pendiente de esta empresa, se
    verifica con la pasarela (T8, S9) y solo un pago aprobado renueva. En cualquier otro
    caso solo avisa que el pago quedó pendiente y la renovación la hace el superadmin.
    """
    if tipo_plan not in ('mensual', 'anual'):
        raise Http404("Tipo de plan no válido.")
    plan = get_object_or_404(Plan, id=plan_id)
    empresa = request.empresa
    if empresa is None:
        # Un superadmin no pertenece a ninguna empresa: no hay nada que confirmar (B2).
        messages.info(request, "Tu usuario no pertenece a ninguna empresa, así que no hay un pago que confirmar.")
        return redirect('dashboard_router')

    respuesta = _confirmar_pago_con_pasarela(request, empresa, plan, tipo_plan)
    if respuesta is not None:
        return respuesta

    # Aviso para que el superadmin pueda encontrar los pagos pendientes de confirmar.
    logger.warning(
        "Pago pendiente de confirmar: empresa_id=%s plan_id=%s tipo_plan=%s",
        empresa.id, plan.id, tipo_plan,
    )
    messages.info(
        request,
        "Recibimos tu pago. Lo confirmaremos en breve y tu plan se renovará; "
        "si ya pasaron 24 horas, contacta a soporte.",
    )
    if not empresa.acceso_activo:
        return redirect('cuenta_suspendida')
    return redirect('dashboard_router')