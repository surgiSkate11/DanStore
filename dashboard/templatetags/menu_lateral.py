"""Módulo activo del menú lateral (T5 · S5 de odd/tasks/lote-2-diseno.md).

settings.py no se toca (S7, L5), así que el mapa «nombre de URL → grupo y opción del menú»
vive aquí y se usa desde las plantillas (`_sidebar.html` y `_bottombar.html`):

    {% load menu_lateral %}
    {% menu_activo request.resolver_match.url_name as menu %}
    <a href="..."{% aria_actual menu 'lista_ventas' %}>
    {% grupo_abierto menu 'ventas' as abierto %}

Una página que es una opción del menú marca esa opción con aria-current="page".
Una subpágina (editar, detalle, gestionar...) marca la opción padre con aria-current="true".
"""
from django import template
from django.utils.safestring import mark_safe

register = template.Library()

# Páginas que son, por sí mismas, una opción del menú: nombre de URL -> (grupo, opción).
# La opción es el nombre de URL con el que la plantilla pregunta (`aria_actual menu '...'`).
PAGINAS = {
    # Inicio y reportes (grupo sin acordeón)
    'dashboard_router': ('general', 'dashboard_router'),
    'dashboard_tenant': ('general', 'dashboard_router'),
    'home': ('general', 'dashboard_router'),
    'tenant_reportes': ('general', 'tenant_reportes'),
    # Productos
    'lista_productos': ('productos', 'lista_productos'),
    'crear_producto': ('productos', 'crear_producto'),
    'importar_excel': ('productos', 'importar_excel'),
    'sincronizar_sheets': ('productos', 'sincronizar_sheets'),
    # Catálogo
    'personalizar_catalogo': ('catalogos', 'personalizar_catalogo'),
    'generar_catalogo': ('catalogos', 'generar_catalogo'),
    # Clientes
    'lista_clientes': ('clientes', 'lista_clientes'),
    'crear_cliente': ('clientes', 'crear_cliente'),
    # Ventas
    'lista_ventas': ('ventas', 'lista_ventas'),
    'lista_deudas': ('ventas', 'lista_deudas'),
    'panel_pedidos': ('ventas', 'panel_pedidos'),
    'crear_venta': ('ventas', 'crear_venta'),
    'canjear_cupon': ('ventas', 'canjear_cupon'),  # Referidos R0b
    'configuracion_facturas': ('ventas', 'configuracion_facturas'),
    # Sorteos
    'lista_sorteos': ('sorteos', 'lista_sorteos'),
    'crear_sorteo': ('sorteos', 'crear_sorteo'),
    # Referidos (R1a)
    'programa_referidos': ('referidos', 'programa_referidos'),
    # Tienda en línea
    'datos_tienda': ('tienda', 'datos_tienda'),
    'configuracion_tienda': ('tienda', 'configuracion_tienda'),
    # Tienda en línea: pantallas del módulo (Tienda T1/T3/T7)
    'diseno_tienda': ('tienda', 'diseno_tienda'),
    'entrega_tienda': ('tienda', 'entrega_tienda'),
    'horarios_tienda': ('tienda', 'horarios_tienda'),
    'negocio_mega_ubicacion': ('tienda', 'negocio_mega_ubicacion'),  # Mega sistema F5
    'cuentas_bancarias': ('tienda', 'cuentas_bancarias'),
    'lista_resenas': ('tienda', 'lista_resenas'),  # P3: reseñas de los clientes
    # Administración del software (superadmin)
    'dashboard_saas': ('saas', 'dashboard_saas'),
    'saas_empresas': ('saas', 'saas_empresas'),
    'saas_tickets': ('saas', 'saas_tickets'),
    'saas_pagos': ('saas', 'saas_pagos'),
    'saas_control_panel': ('saas', 'saas_control_panel'),
    'saas_configuracion': ('saas', 'saas_configuracion'),
    'mega_lista': ('saas', 'mega_lista'),  # Mega sistema F1
}

# Subpáginas: nombre de URL -> (grupo, opción padre que se resalta).
SUBPAGINAS = {
    'top_clientes': ('general', 'tenant_reportes'),
    # Productos
    'editar_producto': ('productos', 'lista_productos'),
    'ajustes_inventario': ('productos', 'lista_productos'),  # Tienda T1
    'eliminar_producto': ('productos', 'lista_productos'),
    'descargar_plantilla': ('productos', 'importar_excel'),
    # Catálogo
    'preview_catalogo': ('catalogos', 'generar_catalogo'),
    'descargar_catalogo': ('catalogos', 'generar_catalogo'),
    # Clientes
    'detalle_cliente': ('clientes', 'lista_clientes'),
    'editar_cliente': ('clientes', 'lista_clientes'),
    'exportar_clientes_csv': ('clientes', 'lista_clientes'),
    # Ventas
    'detalle_venta': ('ventas', 'lista_ventas'),
    'editar_venta': ('ventas', 'lista_ventas'),
    'factura_pdf': ('ventas', 'lista_ventas'),
    'generar_factura_pdf': ('ventas', 'lista_ventas'),
    'generar_comprobante_deuda_pdf': ('ventas', 'lista_deudas'),
    'panel_pedido_accion': ('ventas', 'panel_pedidos'),
    # Sorteos
    'detalle_sorteo': ('sorteos', 'lista_sorteos'),
    'ejecutar_sorteo': ('sorteos', 'lista_sorteos'),
    'sortear_ganador': ('sorteos', 'lista_sorteos'),
    'registrar_resultado': ('sorteos', 'lista_sorteos'),
    'finalizar_sorteo': ('sorteos', 'lista_sorteos'),
    'gestionar_participantes': ('sorteos', 'lista_sorteos'),
    'agregar_participante': ('sorteos', 'lista_sorteos'),
    'eliminar_participante': ('sorteos', 'lista_sorteos'),
    'gestionar_premios': ('sorteos', 'lista_sorteos'),
    'agregar_premio': ('sorteos', 'lista_sorteos'),
    'eliminar_premio': ('sorteos', 'lista_sorteos'),
    # Referidos (R1a): las acciones del programa resaltan su pantalla
    'guardar_programa_referidos': ('referidos', 'programa_referidos'),
    'estado_programa_referidos': ('referidos', 'programa_referidos'),
    # Administración del software
    'toggle_estado_empresa': ('saas', 'saas_empresas'),
    'exportar_empresas_csv': ('saas', 'saas_empresas'),
    'saas_renovar_suscripcion': ('saas', 'saas_empresas'),
    'saas_aprobar_pago': ('saas', 'saas_pagos'),
    'saas_rechazar_pago': ('saas', 'saas_pagos'),
    'saas_configuracion_test_smtp': ('saas', 'saas_configuracion'),
    'saas_listar_registros': ('saas', 'saas_control_panel'),
    'saas_crear_registro': ('saas', 'saas_control_panel'),
    'saas_editar_registro': ('saas', 'saas_control_panel'),
    'saas_eliminar_registro': ('saas', 'saas_control_panel'),
    # Mega sistema F1
    'mega_ficha': ('saas', 'mega_lista'),
    'mega_activar': ('saas', 'mega_lista'),
    'mega_desactivar': ('saas', 'mega_lista'),
    'mega_ficha_categoria': ('saas', 'mega_lista'),
    'mega_historial': ('saas', 'mega_lista'),
}

SIN_ACTIVO = {'grupo': '', 'opcion': '', 'exacta': False}


def calcular_menu_activo(url_name):
    """Devuelve {'grupo', 'opcion', 'exacta'} para el nombre de URL dado (vacío si no pertenece al menú)."""
    if url_name in PAGINAS:
        grupo, opcion = PAGINAS[url_name]
        return {'grupo': grupo, 'opcion': opcion, 'exacta': True}
    if url_name in SUBPAGINAS:
        grupo, opcion = SUBPAGINAS[url_name]
        return {'grupo': grupo, 'opcion': opcion, 'exacta': False}
    return dict(SIN_ACTIVO)


@register.simple_tag
def menu_activo(url_name):
    return calcular_menu_activo(url_name or '')


@register.simple_tag
def aria_actual(menu, opcion):
    """` aria-current="page"` en la página exacta, ` aria-current="true"` en una subpágina, o nada."""
    if not menu or menu.get('opcion') != opcion:
        return ''
    return mark_safe(' aria-current="page"' if menu.get('exacta') else ' aria-current="true"')


@register.simple_tag
def grupo_abierto(menu, grupo):
    """True si el grupo contiene la página actual (el servidor lo deja abierto)."""
    return bool(menu) and menu.get('grupo') == grupo
