"""Rutas públicas de la tienda para el cliente con sesión (`/tienda/<slug>/cuenta/...`). Se montan en la raíz."""
from django.urls import path

from . import views_direcciones as vistas

urlpatterns = [
    path('tienda/<slug:slug>/cuenta/', vistas.mi_cuenta, name='tienda_mi_cuenta'),
    path('tienda/<slug:slug>/cuenta/direcciones/nueva/', vistas.direccion_nueva, name='tienda_direccion_nueva'),
    path('tienda/<slug:slug>/cuenta/direcciones/<int:direccion_id>/editar/', vistas.direccion_editar,
         name='tienda_direccion_editar'),
    path('tienda/<slug:slug>/cuenta/direcciones/<int:direccion_id>/eliminar/', vistas.direccion_eliminar,
         name='tienda_direccion_eliminar'),
    path('tienda/<slug:slug>/cuenta/direcciones/<int:direccion_id>/predeterminada/', vistas.direccion_predeterminada,
         name='tienda_direccion_predeterminada'),
]
