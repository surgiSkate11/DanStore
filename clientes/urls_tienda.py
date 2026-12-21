"""Rutas del cliente ya ingresado en una tienda (se montan bajo `tienda/<slug>/`)."""
from django.urls import path

from . import views_tienda

urlpatterns = [
    path('mis-pedidos/', views_tienda.tienda_mis_pedidos, name='tienda_mis_pedidos'),
    path('mis-pedidos/<uuid:token>/resenar/', views_tienda.resena_crear, name='resena_crear'),
]
