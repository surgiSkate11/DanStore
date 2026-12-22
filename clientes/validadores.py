"""Cédula y RUC ecuatorianos con dígito verificador (Compra robusta T2, S5).

- Cédula: 10 dígitos, provincia 01-24 o 30, tercer dígito menor a 6, módulo 10.
- RUC de persona natural: una cédula válida + establecimiento (001 en adelante).
- RUC de sociedad privada (tercer dígito 9): módulo 11 sobre 9 dígitos + establecimiento.
- RUC de entidad pública (tercer dígito 6): módulo 11 sobre 8 dígitos + establecimiento de 4 dígitos.
- El consumidor final (solo nueves, 13 del SRI o los 10 de antes) siempre es válido: no identifica a nadie.
"""
import re

MENSAJE_CEDULA_RUC_INVALIDO = 'La cédula o RUC no es válido'

_SOLO_DIGITOS = re.compile(r'^[0-9]+$')


def limpiar_identificacion(valor):
    """Quita espacios y guiones (la gente escribe 010-203-0405)."""
    return re.sub(r'[\s-]', '', valor or '')


def _provincia_valida(digitos):
    provincia = int(digitos[:2])
    return 1 <= provincia <= 24 or provincia == 30


def _modulo10(digitos):
    suma = 0
    for posicion, digito in enumerate(digitos[:9]):
        producto = int(digito) * (2 if posicion % 2 == 0 else 1)
        suma += producto - 9 if producto > 9 else producto
    return (10 - suma % 10) % 10 == int(digitos[9])


def _modulo11(digitos, coeficientes, posicion_verificador):
    suma = sum(int(d) * c for d, c in zip(digitos, coeficientes))
    verificador = 11 - suma % 11
    if verificador == 11:
        verificador = 0
    return verificador == int(digitos[posicion_verificador])


def es_cedula_valida(valor):
    digitos = limpiar_identificacion(valor)
    return (
        len(digitos) == 10 and bool(_SOLO_DIGITOS.match(digitos)) and _provincia_valida(digitos)
        and int(digitos[2]) < 6 and _modulo10(digitos)
    )


def es_ruc_valido(valor):
    digitos = limpiar_identificacion(valor)
    if len(digitos) != 13 or not _SOLO_DIGITOS.match(digitos) or not _provincia_valida(digitos):
        return False
    tercero = int(digitos[2])
    if tercero < 6:
        return _modulo10(digitos[:10]) and digitos[10:] != '000'
    if tercero == 9:
        return _modulo11(digitos, (4, 3, 2, 7, 6, 5, 4, 3, 2), 9) and digitos[10:] != '000'
    if tercero == 6:
        return _modulo11(digitos, (3, 2, 7, 6, 5, 4, 3, 2), 8) and digitos[9:] != '0000'
    return False


def es_consumidor_final(valor):
    """Solo nueves de 10 o 13 dígitos: el consumidor final del SRI (y su valor viejo)."""
    digitos = limpiar_identificacion(valor)
    return len(digitos) in (10, 13) and set(digitos) == {'9'}


def es_identificacion_valida(valor):
    """True para una cédula, un RUC o el consumidor final que pasan su dígito verificador."""
    return es_consumidor_final(valor) or es_cedula_valida(valor) or es_ruc_valido(valor)
