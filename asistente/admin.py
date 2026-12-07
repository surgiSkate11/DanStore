from django import forms
from django.contrib import admin
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters

from .models import AvisoPedido, CanalWhatsApp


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
