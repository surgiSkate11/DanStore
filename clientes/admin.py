# El admin de clientes y ventas vive en la app 'ventas'; aquí solo lo propio de la tienda online.
from django.contrib import admin

from .models import DireccionEntrega


@admin.register(DireccionEntrega)
class DireccionEntregaAdmin(admin.ModelAdmin):
    list_display = ('alias', 'direccion', 'zona', 'cuenta', 'predeterminada', 'actualizado_en')
    list_filter = ('predeterminada',)
    search_fields = ('alias', 'direccion', 'cuenta__nombre', 'cuenta__email', 'cuenta__cedula')
    raw_id_fields = ('cuenta', 'zona')
