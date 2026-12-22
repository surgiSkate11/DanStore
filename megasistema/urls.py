from django.urls import path

from . import views

# Se incluye bajo «saas/mega/» (tiendita_project/urls.py). Solo superadmin.
urlpatterns = [
    path('', views.lista, name='mega_lista'),
    path('historial/', views.historial, name='mega_historial'),
    path('<int:empresa_id>/', views.ficha, name='mega_ficha'),
    path('<int:empresa_id>/activar/', views.activar, name='mega_activar'),
    path('<int:empresa_id>/desactivar/', views.desactivar, name='mega_desactivar'),
    path('<int:empresa_id>/categoria/', views.guardar_categoria, name='mega_ficha_categoria'),
]
