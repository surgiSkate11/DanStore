"""Configuración del programa de referidos (R1a, S3, S4, S12). La vista solo llama a este módulo.

- `guardar_configuracion` valida TODO antes de escribir y reemplaza los niveles en una transacción: si algo
  falla, los niveles anteriores quedan intactos. Devuelve la lista de avisos (no bloquean) o lanza
  `ConfiguracionError` con todos los motivos, en español.
- Todo se busca SIEMPRE dentro de la empresa: un producto de otra tienda responde como uno inexistente.
- Cualquier entrada rara (texto, números gigantes, listas mal formadas) termina en un mensaje, nunca en un 500.
"""
import re
from decimal import ROUND_HALF_UP, Decimal
from itertools import zip_longest

from django.db import IntegrityError, transaction

from productos.models import Producto
from ventas.auditoria import auditar

from .models import (EVENTOS, MAX_NIVELES, TIPOS_PREMIO, NivelProductoPremio, NivelReferido,
                     ProgramaReferidos)

MAX_VALOR_FIJO = Decimal('1000000')
MAX_CANTIDAD_REFERIDOS = 1000
MAX_CANTIDAD_PRODUCTO = 999
MAX_LIMITE_MES = 100000
MAX_LEIDOS = 100  # índices de nivel que se leen de un formulario (el límite real lo valida el servidor)
MAX_PRODUCTOS_LEIDOS = 50
PARAMETROS = {  # campo -> (mínimo, máximo, descripción para el mensaje)
    'referidos_por_dia': (1, 1000, 'Los referidos por día de cada referidor'),
    'premios_por_mes': (0, MAX_LIMITE_MES, 'El tope mensual de premios'),
    'dias_liberacion': (0, 30, 'Los días de espera antes de liberar un premio'),
}
ESTADOS_POR_ACCION = {'activar': 'activo', 'pausar': 'pausado', 'terminar': 'terminado'}
_EVENTO_TEXTO = {'verificacion': 'con la cuenta verificada', 'primera_compra': 'con su primera compra'}
_CLAVE_FORM = re.compile(r'^nivel-([0-9]{1,4})-([a-z_-]+)$')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
_CAMPOS_TEXTO = ('nombre', 'evento', 'cantidad', 'tipo_premio', 'valor', 'vigencia_dias', 'limite_mes')


class ConfiguracionError(Exception):
    """Uno o varios errores de negocio con mensajes en español listos para mostrarse como avisos."""

    def __init__(self, errores):
        self.errores = [errores] if isinstance(errores, str) else list(errores)
        super().__init__(' '.join(self.errores))


def _entero(valor):
    """Entero no negativo de hasta 9 dígitos, o None si es basura (decimales, signos, notación científica)."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor if 0 <= valor < 10 ** 9 else None
    texto = str(valor if valor is not None else '').strip()
    return int(texto) if re.fullmatch(r'[0-9]{1,9}', texto) else None


def _decimal(valor):
    """Decimal no negativo redondeado a centavos (acepta coma), o None. Se valida YA redondeado."""
    texto = str(valor if valor is not None else '').strip().replace(',', '.')
    if not re.fullmatch(r'[0-9]{1,10}(\.[0-9]{1,6})?', texto):
        return None
    return Decimal(texto).quantize(Decimal('0.01'), ROUND_HALF_UP)


def _en_rango(valor, minimo, maximo):
    numero = _entero(valor)
    return numero if numero is not None and minimo <= numero <= maximo else None


def _filas_productos(valor):
    """Lista de (id, cantidad) crudos, o None si la estructura no es válida."""
    if valor is None:
        return []
    if not isinstance(valor, (list, tuple)):
        return None
    filas = []
    for fila in valor:
        if not isinstance(fila, (list, tuple)) or len(fila) != 2:
            return None
        filas.append(tuple(fila))
    return filas


def _validar_nivel(posicion, datos, por_id, errores, avisos):
    """Devuelve el nivel limpio (o None si es inválido, tras anotar sus errores)."""
    crudo = {campo: datos.get(campo) for campo in _CAMPOS_TEXTO}
    nombre = crudo['nombre'].strip() if isinstance(crudo['nombre'], str) else ''
    nombre_valido = bool(nombre) and len(nombre) <= 80 and not _CONTROL.search(nombre)
    etiqueta = f'Nivel {posicion}' + (f' «{nombre}»' if nombre_valido else '')
    problemas = []

    if not nombre_valido:
        problemas.append('escribe el nombre del nivel (hasta 80 letras)')
    evento = crudo['evento'] if isinstance(crudo['evento'], str) and crudo['evento'] in dict(EVENTOS) else None
    if evento is None:
        problemas.append('elige un evento válido (cuenta verificada o primera compra)')
    cantidad = _en_rango(crudo['cantidad'], 1, MAX_CANTIDAD_REFERIDOS)
    if cantidad is None:
        problemas.append(f'la cantidad de referidos debe ser un número entre 1 y {MAX_CANTIDAD_REFERIDOS}')
    vigencia = _en_rango(crudo['vigencia_dias'], 1, 365)
    if vigencia is None:
        problemas.append('la vigencia debe ser de 1 a 365 días')
    limite = _en_rango(0 if crudo['limite_mes'] in (None, '') else crudo['limite_mes'], 0, MAX_LIMITE_MES)
    if limite is None:
        problemas.append(f'el límite mensual debe ser un número entre 0 y {MAX_LIMITE_MES} (0 = sin límite)')

    tipo = crudo['tipo_premio'] if isinstance(crudo['tipo_premio'], str) and crudo['tipo_premio'] in dict(TIPOS_PREMIO) else None
    valor, productos = Decimal(0), []
    if tipo is None:
        problemas.append('elige un tipo de premio válido')
    elif tipo == 'productos':
        productos = _validar_productos(datos.get('productos'), por_id, problemas, avisos, etiqueta)
    else:
        valor = _decimal(crudo['valor'])
        if valor is None or valor <= 0:
            problemas.append('el descuento debe ser un número mayor que 0')
        elif tipo == 'descuento_pct' and valor > 100:
            problemas.append('el descuento en porcentaje no puede pasar de 100')
        elif valor > MAX_VALOR_FIJO:
            problemas.append(f'el descuento no puede pasar de {MAX_VALOR_FIJO:.0f}')

    if problemas:
        errores.extend(f'{etiqueta}: {problema}.' for problema in problemas)
        return None
    return {'nombre': nombre, 'evento': evento, 'cantidad': cantidad, 'tipo_premio': tipo, 'valor': valor,
            'vigencia_dias': vigencia, 'repetible': bool(datos.get('repetible')), 'limite_mes': limite,
            'productos': productos}


def _validar_productos(crudos, por_id, problemas, avisos, etiqueta):
    filas = _filas_productos(crudos)
    if filas is None:
        problemas.append('los productos del premio no son válidos')
        return []
    if not filas:
        problemas.append('elige al menos un producto para el premio')
        return []
    productos, vistos = [], set()
    for bruto_id, bruta_cantidad in filas:
        producto = por_id.get(_entero(bruto_id))
        cantidad = _en_rango(bruta_cantidad, 1, MAX_CANTIDAD_PRODUCTO)
        if producto is None:
            problemas.append('uno de los productos ya no existe en tu tienda; quítalo y elige otro')
        elif producto.pk in vistos:
            problemas.append(f'el producto «{producto.nombre}» está repetido')
        elif cantidad is None:
            problemas.append(f'la cantidad de «{producto.nombre}» debe ser un número entre 1 y {MAX_CANTIDAD_PRODUCTO}')
        else:
            vistos.add(producto.pk)
            productos.append((producto, cantidad))
            if producto.stock < cantidad or producto.estado != 'disponible':
                avisos.append(f'{etiqueta}: el producto «{producto.nombre}» está sin stock suficiente o no '
                              'disponible; el premio no se podrá entregar hasta que lo repongas.')
    return productos


def _validar_coherencia(niveles, errores):
    """Dentro de un evento, los niveles que no se repiten piden cantidades estrictamente crecientes."""
    previo = {}
    for posicion, nivel in enumerate(niveles, 1):
        if nivel is None or nivel['repetible']:
            continue
        anterior = previo.get(nivel['evento'])
        if anterior and nivel['cantidad'] <= anterior[1]:
            errores.append(
                f"Nivel {posicion} «{nivel['nombre']}» pide {nivel['cantidad']} referidos "
                f"{_EVENTO_TEXTO[nivel['evento']]}, pero el nivel anterior del mismo evento (nivel {anterior[0]}) "
                f'ya pide {anterior[1]}. Sube la cantidad de este nivel o baja la del anterior.')
        previo[nivel['evento']] = (posicion, nivel['cantidad'])


def validar_niveles(empresa, niveles):
    """Devuelve (niveles limpios, avisos) o lanza ConfiguracionError. No escribe nada."""
    if not isinstance(niveles, (list, tuple)) or not all(isinstance(n, dict) for n in niveles):
        raise ConfiguracionError('Los niveles enviados no son válidos.')
    if not niveles:
        raise ConfiguracionError('Agrega al menos un nivel al programa.')
    if len(niveles) > MAX_NIVELES:
        raise ConfiguracionError(f'Puedes tener máximo {MAX_NIVELES} niveles.')
    ids = {_entero(fila[0]) for nivel in niveles for fila in _filas_productos(nivel.get('productos')) or []}
    por_id = {p.pk: p for p in Producto.objects.filter(empresa=empresa, pk__in=ids - {None})}  # solo ESTA empresa
    errores, avisos = [], []
    limpios = [_validar_nivel(i, n, por_id, errores, avisos) for i, n in enumerate(niveles, 1)]
    _validar_coherencia(limpios, errores)
    if errores:
        raise ConfiguracionError(errores)
    return limpios, avisos


def _validar_parametros(parametros):
    if parametros is None:
        return {}
    if not isinstance(parametros, dict):
        raise ConfiguracionError('Los parámetros del programa no son válidos.')
    limpios, errores = {}, []
    for campo, (minimo, maximo, texto) in PARAMETROS.items():
        if parametros.get(campo) is None:
            continue
        valor = _en_rango(parametros[campo], minimo, maximo)
        if valor is None:
            errores.append(f'{texto} debe ser un número entre {minimo} y {maximo}.')
        else:
            limpios[campo] = valor
    if errores:
        raise ConfiguracionError(errores)
    return limpios


def guardar_configuracion(empresa, niveles, parametros=None, usuario=None):
    """Valida y reemplaza los niveles (y los parámetros, si vienen) del programa. Devuelve los avisos."""
    limpios, avisos = validar_niveles(empresa, niveles)
    cambios = _validar_parametros(parametros)
    programa = ProgramaReferidos.de(empresa)
    try:
        with transaction.atomic():
            programa = ProgramaReferidos.objects.select_for_update().get(pk=programa.pk, empresa=empresa)
            for campo, valor in cambios.items():
                setattr(programa, campo, valor)
            programa.save()
            programa.niveles.all().delete()  # los premios ya ganados guardan su propia copia de reglas
            filas = []
            for orden, datos in enumerate(limpios, 1):
                nivel = NivelReferido.objects.create(
                    programa=programa, orden=orden, **{k: v for k, v in datos.items() if k != 'productos'})
                filas.extend(NivelProductoPremio(nivel=nivel, producto=producto, nombre=producto.nombre[:200],
                                                 cantidad=cantidad) for producto, cantidad in datos['productos'])
            NivelProductoPremio.objects.bulk_create(filas)
            auditar(empresa, usuario, 'referidos_configurar', programa,
                    'Configuración del programa de referidos guardada',
                    {'niveles': len(limpios), 'estado': programa.estado})
    except IntegrityError:
        raise ConfiguracionError('No pudimos guardar porque tus productos cambiaron al mismo tiempo. '
                                 'Inténtalo de nuevo.') from None
    return avisos


def cambiar_estado(empresa, accion, usuario=None):
    """Activa, pausa o termina el programa. Los premios ya ganados no se tocan."""
    nuevo = ESTADOS_POR_ACCION.get(accion) if isinstance(accion, str) else None
    if nuevo is None:
        raise ConfiguracionError('Elige una acción válida: activar, pausar o terminar.')
    programa = ProgramaReferidos.de(empresa)
    with transaction.atomic():
        programa = ProgramaReferidos.objects.select_for_update().get(pk=programa.pk, empresa=empresa)
        if programa.estado == nuevo:
            raise ConfiguracionError(f'El programa ya está {programa.get_estado_display().lower()}.')
        if nuevo == 'activo' and not programa.niveles.filter(activo=True).exists():
            raise ConfiguracionError('Guarda al menos un nivel antes de activar el programa.')
        anterior, programa.estado = programa.estado, nuevo
        programa.save(update_fields=['estado', 'actualizado_en'])
        auditar(empresa, usuario, 'referidos_estado', programa, f'Programa de referidos: {anterior} a {nuevo}',
                {'antes': anterior, 'despues': nuevo})
    return programa


def niveles_desde_post(post):
    """Niveles crudos del formulario (campos `nivel-<i>-<campo>`), en orden de índice. Nunca lanza."""
    indices = sorted({int(m.group(1)) for m in map(_CLAVE_FORM.match, post.keys()) if m})[:MAX_LEIDOS]
    niveles = []
    for i in indices:
        nivel = {campo: str(post.get(f'nivel-{i}-{campo}', ''))[:200] for campo in _CAMPOS_TEXTO}
        nivel['repetible'] = f'nivel-{i}-repetible' in post
        filas = zip_longest(post.getlist(f'nivel-{i}-producto')[:MAX_PRODUCTOS_LEIDOS],
                            post.getlist(f'nivel-{i}-cantidad-producto')[:MAX_PRODUCTOS_LEIDOS], fillvalue='')
        nivel['productos'] = [(str(p)[:20], str(c)[:20]) for p, c in filas]
        niveles.append(nivel)
    return niveles


def parametros_desde_post(post):
    return {campo: (str(post.get(campo))[:20] if campo in post else None) for campo in PARAMETROS}
