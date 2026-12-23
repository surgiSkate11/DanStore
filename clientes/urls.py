from django.urls import path
from . import views

urlpatterns = [
    path('', views.lista_clientes, name='lista_clientes'),
    path('crear/', views.crear_cliente, name='crear_cliente'),
    path('exportar/csv/', views.exportar_clientes_csv, name='exportar_clientes_csv'),
    path('<int:cliente_id>/', views.detalle_cliente, name='detalle_cliente'),
    path('<int:cliente_id>/editar/', views.editar_cliente, name='editar_cliente'),
    path('<int:cliente_id>/acceso-tienda/', views.dar_acceso_tienda, name='dar_acceso_tienda'),
    path('<int:cliente_id>/acceso-tienda/estado/', views.estado_acceso_tienda, name='estado_acceso_tienda'),
    path('<int:cliente_id>/cupones/otorgar/', views.otorgar_cupon, name='otorgar_cupon'),
    path('<int:cliente_id>/cupones/<int:cupon_id>/anular/', views.anular_cupon, name='anular_cupon'),
]
