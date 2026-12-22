from django.urls import path

from . import views, views_cliente

# Se incluye bajo «saas/mega/» (tiendita_project/urls.py). Solo superadmin.
urlpatterns = [
    path('', views.lista, name='mega_lista'),
    path('historial/', views.historial, name='mega_historial'),
    path('directorio/', views.directorio, name='mega_directorio'),
    path('vista-cliente/', views_cliente.vista_cliente, name='mega_vista_cliente'),
    path('vista-cliente/<int:empresa_id>/', views_cliente.vista_cliente, name='mega_vista_cliente'),
    path('<int:empresa_id>/', views.ficha, name='mega_ficha'),
    path('<int:empresa_id>/activar/', views.activar, name='mega_activar'),
    path('<int:empresa_id>/desactivar/', views.desactivar, name='mega_desactivar'),
    path('<int:empresa_id>/categoria/', views.guardar_categoria, name='mega_ficha_categoria'),
]
