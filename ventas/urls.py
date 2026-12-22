from django.urls import path
from . import views, views_mis_pedidos, views_panel_pedidos, views_seguimiento_estado

urlpatterns = [
    # Lista de ventas
    path('', views.lista_ventas, name='lista_ventas'),
    
    # Lista de deudas
    path('deudas/', views.lista_deudas, name='lista_deudas'),
    
    # Crear venta
    path('crear/', views.crear_venta, name='crear_venta'),
    
    # Búsqueda de productos para la venta rápida
    path('api/productos/', views.api_buscar_productos, name='api_buscar_productos'),

    # Panel de pedidos del dueño (T5): lista y acciones (POST)
    path('pedidos/', views_panel_pedidos.panel_pedidos, name='panel_pedidos'),
    path('pedidos/<int:venta_id>/<str:accion>/', views_panel_pedidos.panel_pedido_accion, name='panel_pedido_accion'),

    # Editar venta
    path('<int:venta_id>/editar/', views.editar_venta, name='editar_venta'),
    path('<int:venta_id>/anular/', views.anular_venta, name='anular_venta'),
    path('<int:venta_id>/reenviar-factura/', views.reenviar_factura, name='reenviar_factura'),
    
    # Detalle de venta
    path('<int:venta_id>/', views.detalle_venta, name='detalle_venta'),
    
    # Generar PDF
    path('<int:venta_id>/factura/', views.factura_pdf, name='factura_pdf'),
    path('<int:venta_id>/factura/', views.factura_pdf, name='generar_factura_pdf'),
    
    # Generar PDF de deuda por cliente
    path('deudas/<str:cliente_nombre>/comprobante/', views.generar_comprobante_deuda_pdf, name='generar_comprobante_deuda_pdf'),
    
    # Configuración
    path('configuracion/', views.configuracion_facturas, name='configuracion_facturas'),
]

# Tienda pública para el cliente con sesión (P2): «Mis pedidos». tiendita_project/urls.py lo monta en la raíz,
# porque estas rutas viven bajo /tienda/<slug>/ y no bajo /ventas/.
urlpatterns_tienda = [
    path('tienda/<slug:slug>/mis-pedidos/', views_mis_pedidos.mis_pedidos, name='tienda_mis_pedidos'),
    path('tienda/<slug:slug>/mis-pedidos/<uuid:token>/volver-a-pedir/', views_mis_pedidos.volver_a_pedir,
         name='tienda_volver_a_pedir'),
    path('tienda/<slug:slug>/pedido/<uuid:token>/estado/', views_seguimiento_estado.pedido_estado,
         name='pedido_estado'),
]
