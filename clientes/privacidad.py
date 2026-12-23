"""Acceso, descarga y eliminación de los datos de una cuenta de la tienda (Tienda T4d, S4, LOPDP).

Todo se limita a la empresa de la cuenta. La auditoría guarda solo identificadores y cantidades, nunca datos
personales. Eliminar anonimiza: las ventas se conservan para la contabilidad pero sin vínculo con la persona.
"""
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from ventas.auditoria import auditar

from . import consentimientos
from .models import CuentaCliente

NOMBRE_ELIMINADO = 'Cliente eliminado'
PALABRA_CONFIRMAR = 'ELIMINAR'


def _fecha(valor):
    return valor.isoformat() if valor else None


def exportar_datos(cuenta):
    """Todo lo que la tienda guarda de la cuenta: sus datos, consentimientos y pedidos de ESTA empresa."""
    from ventas.models import Venta
    pedidos = []
    for venta in Venta.objects.filter(empresa=cuenta.empresa_id, cuenta_cliente=cuenta).order_by('fecha', 'pk'):
        lineas = (venta.detalles.values('producto__nombre', 'precio_unitario')
                  .annotate(cantidad=Count('id')).order_by('producto__nombre'))
        pedidos.append({
            'numero': venta.numero_factura, 'fecha': _fecha(venta.fecha), 'estado': venta.get_estado_display(),
            'total': str(venta.total), 'forma_de_pago': venta.metodo_pago, 'entrega': venta.tipo_entrega,
            'direccion_de_entrega': venta.direccion_entrega, 'nombre': venta.nombre_cliente,
            'telefono': venta.telefono_contacto,
            'productos': [{'producto': l['producto__nombre'], 'cantidad': l['cantidad'],
                           'precio': str(l['precio_unitario'])} for l in lineas],
        })
    return {
        'tienda': cuenta.empresa.nombre,
        'generado_en': _fecha(timezone.now()),
        'cuenta': {'nombre': cuenta.nombre, 'telefono': cuenta.telefono, 'correo': cuenta.email,
                   'cedula': cuenta.cedula, 'correo_verificado_en': _fecha(cuenta.email_verificado_en),
                   'creada_en': _fecha(cuenta.creado_en), 'ultimo_ingreso': _fecha(cuenta.ultimo_ingreso)},
        'consentimientos': [{'finalidad': c.finalidad, 'version': c.version, 'otorgado_en': _fecha(c.otorgado_en),
                             'ip': c.ip, 'revocado_en': _fecha(c.revocado_en)}
                            for c in cuenta.consentimientos.filter(empresa=cuenta.empresa_id).order_by('otorgado_en', 'pk')],
        'pedidos': pedidos,
    }


def registrar_descarga(cuenta):
    auditar(cuenta.empresa, None, 'cuenta_cliente_datos_descargados', cuenta, 'El cliente descargó sus datos')


def otorgar_promociones(cuenta, ip=''):
    for finalidad in consentimientos.FINALIDADES_COMERCIALES:
        consentimientos.otorgar(cuenta, finalidad, ip)


def revocar_promociones(cuenta):
    return any([consentimientos.revocar(cuenta, f) for f in consentimientos.FINALIDADES_COMERCIALES])


def promociones_vigentes(cuenta):
    return all(consentimientos.vigente(cuenta, f) for f in consentimientos.FINALIDADES_COMERCIALES)


def eliminar_cuenta(cuenta):
    """Anonimiza la cuenta: sin nombre, correo, teléfono, cédula ni contraseña, e inactiva. Devuelve False si ya estaba."""
    with transaction.atomic():
        actual = CuentaCliente.objects.select_for_update().filter(pk=cuenta.pk, empresa=cuenta.empresa_id).first()
        if actual is None or not actual.activa:
            return False
        for finalidad in consentimientos.FINALIDADES:
            consentimientos.revocar(actual, finalidad)  # el historial queda; ya no hay consentimiento vigente
        actual.nombre, actual.email, actual.telefono, actual.cedula = NOMBRE_ELIMINADO, '', '', ''
        actual.password = make_password(None)
        actual.activa = actual.pendiente_verificacion = False
        actual.codigo_activacion = actual.codigo_verificacion = actual.codigo_referido = ''
        actual.codigo_vence = actual.codigo_verificacion_vence = actual.email_verificado_en = None
        actual.huella_dispositivo = ''
        actual.cliente = None
        actual.save()
        auditar(actual.empresa, None, 'cuenta_cliente_eliminada', actual, 'El cliente eliminó su cuenta')
    return True
