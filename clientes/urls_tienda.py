"""Rutas del cliente ya ingresado en una tienda (se montan UNA vez, bajo `tienda/<slug>/`)."""
from django.urls import path

from . import views_direcciones, views_tienda

urlpatterns = [
    path('mis-pedidos/', views_tienda.tienda_mis_pedidos, name='tienda_mis_pedidos'),
    path('mis-pedidos/<uuid:token>/resenar/', views_tienda.resena_crear, name='resena_crear'),
    # P2: direcciones de entrega guardadas, colgando de «Mi cuenta» (`tienda_mi_cuenta`, en dashboard/urls.py).
    path('mi-cuenta/direcciones/', views_direcciones.mis_direcciones, name='tienda_mis_direcciones'),
    path('mi-cuenta/direcciones/nueva/', views_direcciones.direccion_nueva, name='tienda_direccion_nueva'),
    path('mi-cuenta/direcciones/<int:direccion_id>/editar/', views_direcciones.direccion_editar,
         name='tienda_direccion_editar'),
    path('mi-cuenta/direcciones/<int:direccion_id>/eliminar/', views_direcciones.direccion_eliminar,
         name='tienda_direccion_eliminar'),
    path('mi-cuenta/direcciones/<int:direccion_id>/predeterminada/', views_direcciones.direccion_predeterminada,
         name='tienda_direccion_predeterminada'),
]
