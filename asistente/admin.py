from django import forms
from django.contrib import admin
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters

from .models import (
    AvisoPedido, CanalWhatsApp, ConfigAsistente, ConsumoIA, LimiteAsistentePlan, MensajeRecibido, RespuestaGuardada,
)


class CanalWhatsAppForm(forms.ModelForm):
    """El token es de solo escritura: nunca se muestra el valor guardado (RS-03)."""
    token_nuevo = forms.CharField(
        label='Token de acceso',
        required=False,
        strip=True,
        widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'new-password'}),
        help_text='Se guarda cifrado y no se vuelve a mostrar. Al editar, déjalo vacío para conservar el actual.',
    )

    class Meta:
        model = CanalWhatsApp
        fields = ('empresa', 'phone_number_id', 'numero_dueno', 'activo')

    def clean(self):
        datos = super().clean()
        if not self.instance.pk and not datos.get('token_nuevo'):
            self.add_error('token_nuevo', 'Ingresa el token de acceso del canal.')
        return datos


@admin.register(CanalWhatsApp)
@method_decorator(sensitive_post_parameters('token_nuevo'), name='changeform_view')
class CanalWhatsAppAdmin(admin.ModelAdmin):
    """Solo el superadmin: el canal se da de alta a mano, junto al dueño (S7)."""
    form = CanalWhatsAppForm
    list_display = ('empresa', 'phone_number_id', 'numero_dueno', 'activo', 'actualizado_en')
    list_filter = ('activo',)
    search_fields = ('empresa__nombre', 'phone_number_id')
    fields = ('empresa', 'phone_number_id', 'numero_dueno', 'activo', 'token_nuevo')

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

    def save_model(self, request, obj, form, change):
        token = form.cleaned_data.get('token_nuevo')
        if token:
            obj.token = token
        super().save_model(request, obj, form, change)


@admin.register(AvisoPedido)
class AvisoPedidoAdmin(admin.ModelAdmin):
    """Registro de avisos: solo lectura y solo para superusuarios."""
    list_display = ('venta', 'empresa', 'estado', 'intentos', 'creado_en')
    list_filter = ('estado',)
    search_fields = ('empresa__nombre', 'id_mensaje')
    readonly_fields = ('empresa', 'venta', 'estado', 'intentos', 'id_mensaje', 'error', 'creado_en', 'actualizado_en')

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# Fase 2: asistente de IA (preparado, apagado por defecto).

class SoloSuperusuario:
    """Datos de todas las empresas: solo el superadmin los ve (igual que el canal y los avisos)."""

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


@admin.register(LimiteAsistentePlan)
class LimiteAsistentePlanAdmin(SoloSuperusuario, admin.ModelAdmin):
    list_display = ('plan', 'incluye_asistente', 'conversaciones_mes', 'tokens_dia', 'tokens_mes', 'costo_mes_usd')


@admin.register(ConfigAsistente)
class ConfigAsistenteAdmin(SoloSuperusuario, admin.ModelAdmin):
    list_display = ('empresa', 'habilitado', 'origen', 'modo', 'usar_ia')
    list_filter = ('habilitado', 'origen', 'modo')
    search_fields = ('empresa__nombre',)


@admin.register(RespuestaGuardada)
class RespuestaGuardadaAdmin(SoloSuperusuario, admin.ModelAdmin):
    list_display = ('titulo', 'empresa', 'en_menu', 'orden', 'activa')
    list_filter = ('activa', 'en_menu')
    search_fields = ('titulo', 'empresa__nombre')


@admin.register(ConsumoIA)
class ConsumoIAAdmin(SoloSuperusuario, admin.ModelAdmin):
    list_display = ('creado_en', 'empresa', 'proveedor', 'modelo', 'tokens_entrada', 'tokens_salida',
                    'costo_usd', 'resultado')
    list_filter = ('resultado', 'proveedor')
    date_hierarchy = 'creado_en'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(MensajeRecibido)
class MensajeRecibidoAdmin(SoloSuperusuario, admin.ModelAdmin):
    list_display = ('creado_en', 'empresa', 'numero', 'tipo', 'respondido_con')
    list_filter = ('respondido_con', 'tipo')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
