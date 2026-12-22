from django.urls import path
from . import views, views_panel_pedidos, views_pedidos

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
    path('pedidos/reclamos/<int:reclamo_id>/alternar/', views_panel_pedidos.panel_reclamo_alternar, name='panel_reclamo_alternar'),
    path('pedidos/<int:venta_id>/<str:accion>/', views_panel_pedidos.panel_pedido_accion, name='panel_pedido_accion'),

    # Páginas públicas del pedido de la tienda (solo por el token UUID): el cliente cancela o reclama (T1c, T1d).
    path('pedido/<slug:slug>/<uuid:token>/cancelar/', views_pedidos.pedido_cancelar_cliente, name='pedido_cancelar_cliente'),
    path('pedido/<slug:slug>/<uuid:token>/reclamo/', views_pedidos.pedido_reclamo_enviar, name='pedido_reclamo_enviar'),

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
