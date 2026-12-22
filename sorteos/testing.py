"""Ayuda para pruebas: sorteos y rankings automáticos solo incluyen a clientes con consentimiento (Referidos R3, S11)."""
from clientes import consentimientos
from clientes.models import ConsentimientoCliente, CuentaCliente


def dar_consentimiento_de_sorteos(cliente, empresa):
    """Crea la cuenta de la tienda del cliente (ligada a él) en `empresa` y le da el consentimiento de sorteos."""
    cuenta = CuentaCliente.objects.create(
        empresa=empresa, nombre=cliente.nombre[:120], cedula=cliente.ruc_cedula, cliente=cliente,
        email=f'sorteos-{cliente.pk}-{empresa.pk}@example.com', password='!')
    consentimientos.otorgar(cuenta, ConsentimientoCliente.SORTEOS)
    return cuenta
