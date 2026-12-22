
# Dashboard Principal (HOME)

from django.urls import path

from clientes import views_datos, views_politicas, views_registro
from clientes import views_tienda as views_tienda_clientes
from referidos import views_tienda as views_referidos_tienda
from . import views
from ventas import views_pedidos

urlpatterns = [
    path('', views.home, name='home'),
    path('router/', views.dashboard_router, name='dashboard_router'),
    path('saas/dashboard/', views.dashboard_saas, name='dashboard_saas'),
    path('saas/empresas/', views.saas_empresas, name='saas_empresas'),
    path('saas/empresas/exportar/', views.exportar_empresas_csv, name='exportar_empresas_csv'),
    path('saas/empresas/<int:empresa_id>/toggle/', views.toggle_estado_empresa, name='toggle_estado_empresa'),
    path('saas/tickets/', views.saas_tickets, name='saas_tickets'),
    path('saas/pagos/', views.saas_pagos, name='saas_pagos'),
    path('saas/pagos/<int:pago_id>/aprobar/', views.saas_aprobar_pago, name='saas_aprobar_pago'),
    path('saas/pagos/<int:pago_id>/rechazar/', views.saas_rechazar_pago, name='saas_rechazar_pago'),
    path('saas/equipo/', views.saas_equipo, name='saas_equipo'),
    path('saas/configuracion/', views.saas_configuracion, name='saas_configuracion'),
    path('saas/configuracion/probar-smtp/', views.saas_configuracion_test_smtp, name='saas_configuracion_test_smtp'),
    path('saas/control-panel/', views.saas_control_panel, name='saas_control_panel'),
    path('saas/control-panel/crear/<str:app_label>/<str:model_name>/', views.saas_crear_registro, name='saas_crear_registro'),
    path('saas/control-panel/ver/<str:app_label>/<str:model_name>/', views.saas_listar_registros, name='saas_listar_registros'),
    path('saas/control-panel/editar/<str:app_label>/<str:model_name>/<int:object_id>/', views.saas_editar_registro, name='saas_editar_registro'),
    path('saas/control-panel/renovar-suscripcion/<int:subscription_id>/', views.saas_renovar_suscripcion, name='saas_renovar_suscripcion'),
    path('saas/control-panel/cancelar-suscripcion/<int:subscription_id>/', views.saas_cancelar_suscripcion, name='saas_cancelar_suscripcion'),
    path('saas/control-panel/eliminar/<str:app_label>/<str:model_name>/<int:object_id>/', views.saas_eliminar_registro, name='saas_eliminar_registro'),
    path('app/dashboard/', views.dashboard_tenant, name='dashboard_tenant'),
    path('app/reportes/', views.tenant_reportes, name='tenant_reportes'),
    path('tienda/<slug:slug>/', views.tienda_publica, name='tienda_publica'),
    # Tienda T2/T9: cuentas de clientes de ESTA tienda (no son usuarios del panel); las crea el personal, sin registro libre.
    path('tienda/<slug:slug>/ingresar/', views_tienda_clientes.tienda_ingresar, name='tienda_ingresar'),
    path('tienda/<slug:slug>/salir/', views_tienda_clientes.tienda_salir, name='tienda_salir'),
    path('tienda/<slug:slug>/activar/', views_tienda_clientes.tienda_activar, name='tienda_activar'),
    path('tienda/<slug:slug>/registro/', views_registro.tienda_registro, name='tienda_registro'),
    path('tienda/<slug:slug>/registro/verificar/', views_registro.tienda_registro_verificar, name='tienda_registro_verificar'),
    path('tienda/<slug:slug>/mi-cuenta/', views_tienda_clientes.tienda_mi_cuenta, name='tienda_mi_cuenta'),
    path('tienda/<slug:slug>/mi-cuenta/datos/', views_datos.tienda_mis_datos, name='tienda_mis_datos'),
    # Tienda T4c: política de privacidad y términos de la tienda (públicas).
    path('tienda/<slug:slug>/privacidad/', views_politicas.tienda_privacidad, name='tienda_privacidad'),
    path('tienda/<slug:slug>/terminos/', views_politicas.tienda_terminos, name='tienda_terminos'),
    # Referidos R1b: enlace de invitación (guarda el código en la sesión) y registro SOLO por invitación.
    path('tienda/<slug:slug>/r/<str:codigo>/', views_referidos_tienda.referido_enlace, name='referido_enlace'),
    path('tienda/<slug:slug>/invitacion/', views_referidos_tienda.referido_invitacion, name='referido_invitacion'),
    # Pedidos de la tienda pública (Sprint 1, T3): crear (POST) y página del pedido por token UUID.
    path('tienda/<slug:slug>/pedido/', views_pedidos.pedido_crear, name='pedido_crear'),
    path('tienda/<slug:slug>/pedido/<uuid:token>/', views_pedidos.pedido_publico, name='pedido_publico'),
    # T4: subir el comprobante de transferencia (POST público, solo por el token del pedido).
    path('tienda/<slug:slug>/pedido/<uuid:token>/comprobante/', views_pedidos.comprobante_subir, name='comprobante_subir'),
]