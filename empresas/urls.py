from django.urls import path
from . import views

urlpatterns = [
    # Gestión
    path('roles/', views.lista_roles, name='lista_roles'),
    path('empleados/', views.lista_empleados, name='lista_empleados'),
    path('suspendida/', views.cuenta_suspendida, name='cuenta_suspendida'),
    path('configuracion-inicial/', views.configuracion_inicial, name='configuracion_inicial'),
    path('configuracion-tienda/', views.configuracion_tienda, name='configuracion_tienda'),
    path('configuracion-tienda/datos/', views.datos_tienda, name='datos_tienda'),
    path('configuracion-tienda/diseno/', views.diseno_tienda, name='diseno_tienda'),
    path('configuracion-tienda/entrega/', views.entrega_tienda, name='entrega_tienda'),
    path('configuracion-tienda/horarios/', views.horarios_tienda, name='horarios_tienda'),
    path('configuracion-tienda/cuentas/', views.cuentas_bancarias, name='cuentas_bancarias'),
    path('configuracion-tienda/cuentas/<int:pk>/editar/', views.cuenta_bancaria_editar, name='cuenta_bancaria_editar'),
    path('configuracion-tienda/cuentas/<int:pk>/alternar/', views.cuenta_bancaria_alternar, name='cuenta_bancaria_alternar'),
    path('configuracion-tienda/cuentas/<int:pk>/eliminar/', views.cuenta_bancaria_eliminar, name='cuenta_bancaria_eliminar'),
    path('soporte/crear/', views.crear_ticket, name='crear_ticket'),
    path('pagar/<str:metodo>/<int:plan_id>/<str:tipo_plan>/', views.procesar_pago_saas, name='procesar_pago_saas'),
    path('pago-exitoso/<int:plan_id>/<str:tipo_plan>/', views.pago_exitoso, name='pago_exitoso'),
    path('reportar-transferencia/', views.reportar_pago_transferencia, name='reportar_transferencia'),
]