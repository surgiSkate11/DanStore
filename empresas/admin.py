from django.contrib import admin
from .models import ComprobantePagoSuscripcion, Empresa, PagoSuscripcion, Plan, SuscripcionEmpresa, Ticket, MensajeTicket, ConfiguracionSaaS, HorarioAtencion, CuentaBancaria, PlantillaCorreo


class SinBorradoAdmin(admin.ModelAdmin):
    """Empresa y SuscripcionEmpresa no se borran (S7): borrar la empresa arrastra todos sus datos
    y borrar la suscripción dejaría acceso gratis. Dar de baja = desactivar la empresa."""

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        acciones = super().get_actions(request)
        acciones.pop('delete_selected', None)
        return acciones


@admin.register(Empresa)
class EmpresaAdmin(SinBorradoAdmin):
    list_display = ('nombre', 'slug', 'activa', 'fecha_creacion')
    search_fields = ('nombre', 'slug')
    list_filter = ('activa',)


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'precio_mensual', 'precio_anual')
    filter_horizontal = ('modulos',)


@admin.register(PagoSuscripcion)
class PagoSuscripcionAdmin(SinBorradoAdmin):
    """Solo lectura (T8): los pagos los crea el checkout y los confirma la pasarela."""
    list_display = ('creado', 'empresa', 'plan', 'tipo_plan', 'pasarela', 'monto', 'estado', 'id_pago')
    list_filter = ('estado', 'pasarela')
    search_fields = ('empresa__nombre', 'referencia', 'id_pago')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ComprobantePagoSuscripcion)
class ComprobantePagoSuscripcionAdmin(SinBorradoAdmin):
    """Solo lectura (S11): el dueño los sube y el superadmin los aprueba o rechaza desde el panel Pagos."""
    list_display = ('creado_en', 'empresa', 'plan', 'tipo_plan', 'metodo', 'monto', 'estado', 'revisado_por')
    list_filter = ('estado', 'metodo', 'tipo_plan')
    search_fields = ('empresa__nombre', 'titular', 'cedula', 'sha256')
    readonly_fields = (
        'metodo', 'empresa', 'plan', 'tipo_plan', 'monto', 'titular', 'cedula', 'comprobante',
        'nombre_original', 'tipo_contenido', 'tamano', 'sha256', 'estado', 'motivo_rechazo',
        'ticket', 'creado_por', 'creado_en', 'revisado_por', 'revisado_en',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(SuscripcionEmpresa)
class SuscripcionEmpresaAdmin(SinBorradoAdmin):
    list_display = ('empresa', 'plan', 'tipo_plan', 'fecha_inicio', 'fecha_vencimiento', 'cancelada_en')
    search_fields = ('empresa__nombre', 'plan__nombre')
    list_filter = ('tipo_plan', 'plan')
    readonly_fields = ('fecha_inicio', 'fecha_vencimiento', 'cancelada_en', 'cancelada_por')
    fieldsets = (
        (None, {
            'fields': ('empresa', 'plan', 'tipo_plan'),
            'description': (
                'Las fechas se calculan automáticamente al crear la suscripción según el tipo de plan. '
                'Si cambias el plan o el tipo, el cambio se aplica en la próxima renovación. '
                'Un plan anual vigente no puede pasar a mensual. Para dar de baja una suscripción, cancélala '
                'desde el panel SaaS: no se renueva y sigue activa hasta su vencimiento.'
            ),
        }),
        ('Periodo', {'fields': ('fecha_inicio', 'fecha_vencimiento', 'cancelada_en', 'cancelada_por')}),
    )
    actions = ('renovar_suscripciones',)

    def save_model(self, request, obj, form, change):
        # Al crear, las fechas salen del tipo de plan (S6); al editar no se recalculan.
        if not change:
            obj.iniciar_periodo()
        super().save_model(request, obj, form, change)

    def get_actions(self, request):
        acciones = super().get_actions(request)
        if not request.user.is_superuser:
            acciones.pop('renovar_suscripciones', None)
        return acciones

    @admin.action(description='Renovar suscripciones según su periodo')
    def renovar_suscripciones(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, 'Solo un superadministrador puede renovar suscripciones.', level='ERROR')
            return
        renovadas = 0
        reactivadas = 0

        for suscripcion in queryset.select_related('empresa', 'plan'):
            if not suscripcion.plan:
                self.message_user(
                    request,
                    f"{suscripcion.empresa.nombre} no tiene un plan asignado y no fue renovada.",
                    level='ERROR',
                )
                continue
            if not suscripcion.puede_renovarse:
                self.message_user(
                    request,
                    suscripcion.mensaje_fuera_de_ventana(),
                    level='WARNING',
                )
                continue

            suscripcion.renovar()
            renovadas += 1

            empresa = suscripcion.empresa
            if not empresa.suspension_manual and not empresa.activa:
                empresa.activa = True
                empresa.save(update_fields=['activa'])
                reactivadas += 1

        self.message_user(
            request,
            f"{renovadas} suscripción(es) renovada(s); {reactivadas} empresa(s) reactivada(s).",
        )


class MensajeTicketInline(admin.TabularInline):
    model = MensajeTicket
    extra = 1

@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ('id', 'asunto', 'empresa', 'categoria', 'prioridad', 'estado', 'actualizado_en')
    list_filter = ('estado', 'prioridad', 'categoria', 'creado_en')
    search_fields = ('asunto', 'empresa__nombre', 'id')
    inlines = [MensajeTicketInline]

@admin.register(MensajeTicket)
class MensajeTicketAdmin(admin.ModelAdmin):
    list_display = ('ticket', 'remitente', 'es_staff', 'creado_en')
    list_filter = ('es_staff', 'creado_en')
    search_fields = ('mensaje', 'ticket__asunto', 'remitente__username')

@admin.register(ConfiguracionSaaS)
class ConfiguracionSaaSAdmin(admin.ModelAdmin):
    list_display = ('__str__',)
    def has_add_permission(self, request):
        try:
            # Solo permitir crear un único registro de configuración
            return not ConfiguracionSaaS.objects.exists()
        except Exception:
            return True


@admin.register(HorarioAtencion)
class HorarioAtencionAdmin(admin.ModelAdmin):
    list_display = ('empresa', 'dia_semana', 'abierto', 'apertura', 'cierre')
    list_filter = ('empresa', 'abierto')
    search_fields = ('empresa__nombre',)


@admin.register(CuentaBancaria)
class CuentaBancariaAdmin(admin.ModelAdmin):
    list_display = ('empresa', 'banco', 'tipo', 'numero', 'titular', 'activa')
    list_filter = ('empresa', 'tipo', 'activa')
    search_fields = ('empresa__nombre', 'banco', 'titular', 'numero')


@admin.register(PlantillaCorreo)
class PlantillaCorreoAdmin(admin.ModelAdmin):
    """Referidos R0a: solo el superadmin edita los textos de los correos transaccionales."""
    list_display = ('clave', 'asunto', 'actualizado_en')

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)
