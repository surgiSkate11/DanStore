from django.contrib import admin
from .models import Cliente, ComprobantePago, Venta, DetalleVenta, ConfiguracionFactura, RegistroAuditoria


class DetalleVentaInline(admin.TabularInline):
    """Lote 3c (S5): el detalle de una factura emitida es de solo lectura (cambiarlo descuadra stock y total)."""
    model = DetalleVenta
    extra = 0
    raw_id_fields = ['producto']
    readonly_fields = ['producto', 'precio_unitario']

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'telefono', 'email', 'creado_en']
    search_fields = ['nombre', 'telefono', 'email']
    list_filter = ['creado_en']


@admin.register(Venta)
class VentaAdmin(admin.ModelAdmin):
    list_display = ['numero_factura', 'cliente', 'canal', 'estado', 'fecha', 'fecha_hora_entrega', 'total', 'creado_en']
    list_filter = ['canal', 'estado', 'fecha', 'creado_en']
    search_fields = ['cliente__nombre']
    inlines = [DetalleVentaInline]
    # El estado solo cambia desde el panel de pedidos: el stock descontado se deriva de él (ventas/pedidos.py).
    readonly_fields = ['token', 'estado', 'creado_en', 'actualizado_en']

    def get_readonly_fields(self, request, obj=None):
        # Lote 3c (S5): datos fijos de una factura emitida.
        if obj is not None and obj.estado == 'anulada':
            return [f.name for f in self.model._meta.fields]  # una venta anulada no cambia en nada
        fijos = ['numero_factura', 'empresa', 'cliente', 'porcentaje_iva'] if obj else []
        return list(self.readonly_fields) + fijos

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.estado == 'anulada':
            return False  # se puede ver, no guardar (evita el 500 de Venta.save)
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False  # las facturas se anulan, no se borran

    def get_actions(self, request):
        acciones = super().get_actions(request)
        acciones.pop('delete_selected', None)
        return acciones


@admin.register(RegistroAuditoria)
class RegistroAuditoriaAdmin(admin.ModelAdmin):
    """Solo lectura y solo superusuarios (Lote 3c, S4)."""
    list_display = ['creado', 'empresa', 'usuario', 'accion', 'modelo', 'objeto_id', 'descripcion']
    list_filter = ['accion', 'modelo']
    search_fields = ['descripcion', 'empresa__nombre']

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


@admin.register(ComprobantePago)
class ComprobantePagoAdmin(admin.ModelAdmin):
    list_display = ['venta', 'monto_declarado', 'estado', 'creado_en', 'revisado_por', 'revisado_en']
    list_filter = ['estado', 'creado_en']
    search_fields = ['venta__numero_factura']
    raw_id_fields = ['venta', 'revisado_por']
    readonly_fields = ['creado_en']


@admin.register(ConfiguracionFactura)
class ConfiguracionFacturaAdmin(admin.ModelAdmin):
    list_display = ['nombre_empresa', 'telefono_empresa', 'actualizado_en']
    
    def has_add_permission(self, request):
        # Solo permitir un registro
        return not ConfiguracionFactura.objects.exists()
    
    def has_delete_permission(self, request, obj=None):
        # No permitir eliminar
        return False
