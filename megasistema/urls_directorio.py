from django.urls import path

from . import views_comprador, views_derechos, views_directorio

# Se incluye bajo «explorar/» (tiendita_project/urls.py). Público solo cuando el superadmin abre el directorio.
# Cuenta del comprador (F6): «explorar/cuenta/…» responde 404 mientras el registro global esté cerrado (salvo superadmin).
urlpatterns = [
    path('', views_directorio.inicio, name='explorar_inicio'),
    path('c/<slug:slug>/', views_directorio.categoria, name='explorar_categoria'),
    path('n/<slug:slug>/', views_directorio.negocio, name='explorar_negocio'),
    path('terminos/', views_comprador.terminos, name='explorar_terminos'),
    path('privacidad/', views_comprador.privacidad, name='explorar_privacidad'),
    path('cuenta/', views_comprador.cuenta, name='comprador_cuenta'),
    path('cuenta/registro/', views_comprador.registro, name='comprador_registro'),
    path('cuenta/verificar/', views_comprador.verificar, name='comprador_verificar'),
    path('cuenta/ingresar/', views_comprador.ingresar, name='comprador_ingresar'),
    path('cuenta/salir/', views_comprador.salir, name='comprador_salir'),
    path('cuenta/pedidos/', views_comprador.pedidos, name='comprador_pedidos'),
    path('cuenta/negocios/<slug:slug>/enlazar/', views_comprador.enlazar, name='comprador_enlazar'),
    path('cuenta/negocios/<slug:slug>/desenlazar/', views_derechos.desenlazar, name='comprador_desenlazar'),
    path('cuenta/negocios/<slug:slug>/promociones/revocar/', views_derechos.revocar_promociones,
         name='comprador_revocar_promociones'),
    path('cuenta/descargar/', views_derechos.descargar, name='comprador_descargar'),
    path('cuenta/eliminar/', views_derechos.eliminar, name='comprador_eliminar'),
]
