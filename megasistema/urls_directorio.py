from django.urls import path

from . import views_directorio

# Se incluye bajo «explorar/» (tiendita_project/urls.py). Público solo cuando el superadmin abre el directorio.
urlpatterns = [
    path('', views_directorio.inicio, name='explorar_inicio'),
    path('c/<slug:slug>/', views_directorio.categoria, name='explorar_categoria'),
    path('n/<slug:slug>/', views_directorio.negocio, name='explorar_negocio'),
]
