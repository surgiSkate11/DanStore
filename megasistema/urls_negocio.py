from django.urls import path

from . import views_negocio

# Se incluye bajo «negocio/mega/» (tiendita_project/urls.py). Pantallas del DUEÑO del negocio (no del superadmin).
urlpatterns = [
    path('ubicacion/', views_negocio.ubicacion_del_negocio, name='negocio_mega_ubicacion'),
]
