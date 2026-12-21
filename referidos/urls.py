from django.urls import path

from . import views

urlpatterns = [
    path('', views.programa, name='programa_referidos'),
    path('guardar/', views.guardar_programa, name='guardar_programa_referidos'),
    path('estado/', views.cambiar_estado_programa, name='estado_programa_referidos'),
    path('productos/', views.buscar_productos, name='buscar_productos_referidos'),
]
