"""Textos que ve el cliente sobre un nivel del programa (vista previa del dueño, R1a, S4)."""
from decimal import Decimal

_EVENTOS = {
    'verificacion': ('que verifique su cuenta', 'que verifiquen su cuenta'),
    'primera_compra': ('que haga su primera compra', 'que hagan su primera compra'),
}


def _numero(valor):
    """5.00 -> '5', 12.50 -> '12.5' (sin ceros sobrantes)."""
    texto = f'{Decimal(valor):f}'
    return texto.rstrip('0').rstrip('.') if '.' in texto else texto


def texto_premio(tipo_premio, valor, productos):
    """`productos` es una lista de (nombre, cantidad)."""
    if tipo_premio == 'descuento_fijo':
        return f'un descuento de ${Decimal(valor):.2f}'
    if tipo_premio == 'descuento_pct':
        return f'un {_numero(valor)}% de descuento'
    partes = [f'{cantidad} × {nombre}' for nombre, cantidad in productos]
    if not partes:
        return 'un premio sorpresa'
    return partes[0] if len(partes) == 1 else f"{', '.join(partes[:-1])} y {partes[-1]}"


def texto_vista_previa(*, evento, cantidad, tipo_premio, valor, vigencia_dias, repetible, productos):
    """«Invita a 3 amigos que verifiquen su cuenta y gana 2 × Camiseta. Válido por 30 días.»"""
    singular, plural = _EVENTOS.get(evento, ('que se registre', 'que se registren'))
    amigos = f'1 amigo {singular}' if cantidad == 1 else f'{cantidad} amigos {plural}'
    texto = f'Invita a {amigos} y gana {texto_premio(tipo_premio, valor, productos)}.'
    if repetible:
        texto += f' Se repite cada {"amigo" if cantidad == 1 else f"{cantidad} amigos"}.'
    return f'{texto} Válido por {vigencia_dias} {"día" if vigencia_dias == 1 else "días"}.'
