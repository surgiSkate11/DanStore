"""Mega sistema F1: categorías cortas, interruptor del directorio, ficha por negocio y registro de cambios.

Todas las tablas del mega viven aquí (plan §2.1): ninguna migración en `empresas`, `ventas` ni `clientes`.
El estado `FichaMega.activo` solo debe cambiar con `activacion.cambiar()`, que además agrega el `CambioMega`.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

# Bandera interna: solo `activacion.cambiar` la enciende (con `escritura_del_servicio()`), y solo mientras escribe.
# Fuera de ese bloque, nada puede cambiar `FichaMega.activo` ni agregar/editar/borrar un `CambioMega`
# (ni el panel genérico del superadmin, ni el shell, ni un `update()` masivo).
_servicio_escribiendo = ContextVar('megasistema_servicio_escribiendo', default=False)


@contextmanager
def escritura_del_servicio():
    """Habilita las escrituras reservadas al servicio de activación. Uso exclusivo de `activacion.cambiar`."""
    token = _servicio_escribiendo.set(True)
    try:
        yield
    finally:
        _servicio_escribiendo.reset(token)


def _autorizado():
    return _servicio_escribiendo.get()


MENSAJE_ACTIVO_RESERVADO = 'El estado activo solo cambia desde la ficha del negocio (activacion.cambiar).'
MENSAJE_HISTORIAL_RESERVADO = 'El historial del mega sistema solo se agrega desde la activación de un negocio o del directorio.'
MENSAJE_PUBLICO_RESERVADO = 'El directorio solo se abre o se cierra desde el mega sistema (activacion.cambiar_directorio).'
MENSAJE_REGISTRO_RESERVADO = ('El registro de compradores solo se abre o se cierra desde el mega sistema '
                              '(activacion.cambiar_registro).')
# Interruptores de AjustesMega que solo cambian dentro del servicio: (campo, mensaje).
INTERRUPTORES = (('publico', MENSAJE_PUBLICO_RESERVADO), ('registro_abierto', MENSAJE_REGISTRO_RESERVADO))


class CategoriaMega(models.Model):
    """Lista corta de categorías del directorio; la administra solo el superadmin."""
    nombre = models.CharField('Nombre', max_length=60)
    slug = models.SlugField('Dirección (slug)', max_length=60, unique=True)
    icono = models.CharField('Icono', max_length=40, blank=True,
                             help_text='Nombre de un icono de Bootstrap Icons, por ejemplo: shop.')
    orden = models.PositiveSmallIntegerField('Orden', default=0)
    activa = models.BooleanField('Activa', default=True)

    class Meta:
        verbose_name = 'categoría del mega sistema'
        verbose_name_plural = 'categorías del mega sistema'
        ordering = ['orden', 'nombre']

    def __str__(self):
        return self.nombre


class AjustesMegaQuerySet(models.QuerySet):
    """Bloquea, fuera del servicio, los cambios masivos que abrirían o cerrarían el directorio o el registro sin dejar registro."""

    def update(self, **kwargs):
        if not _autorizado():
            for campo, mensaje in INTERRUPTORES:
                if campo in kwargs:
                    raise ValueError(mensaje)
        return super().update(**kwargs)

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        if not _autorizado():
            for campo, mensaje in INTERRUPTORES:
                if any(getattr(o, campo) for o in objs):
                    raise ValueError(mensaje)
        return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        if not _autorizado():
            for campo, mensaje in INTERRUPTORES:
                if campo in fields:
                    raise ValueError(mensaje)
        return super().bulk_update(objs, fields, *args, **kwargs)

    def delete(self):
        # Borrar la fila abierta cerraría el directorio o el registro sin registro.
        if not _autorizado():
            for campo, mensaje in INTERRUPTORES:
                if self.filter(**{campo: True}).exists():
                    raise ValueError(mensaje)
        return super().delete()


class AjustesMega(models.Model):
    """Interruptores de lanzamiento (una sola fila): ambos nacen apagados y solo cambian desde su servicio.

    `publico` (directorio): `activacion.cambiar_directorio()`. `registro_abierto` (registro global de compradores,
    F6): `activacion.cambiar_registro()`.
    """
    publico = models.BooleanField('Directorio público', default=False,
                                  help_text='Apagado = piloto cerrado: el directorio no se muestra al público.')
    registro_abierto = models.BooleanField('Registro de compradores abierto', default=False,
                                           help_text='Apagado = nadie puede crear ni usar cuentas de comprador '
                                                     '(solo el superadmin, como vista previa).')
    actualizado_en = models.DateTimeField(auto_now=True)

    objects = AjustesMegaQuerySet.as_manager()

    class Meta:
        verbose_name = 'ajustes del mega sistema'
        verbose_name_plural = 'ajustes del mega sistema'

    def __str__(self):
        return 'Ajustes del mega sistema'

    def save(self, *args, **kwargs):
        # Los interruptores solo cambian dentro del servicio: una fila nueva nace cerrada y, si la fila ya existe
        # (aunque la instancia sea nueva con la misma pk), el valor guardado en la base es el que manda.
        campos = kwargs.get('update_fields')
        if not _autorizado():
            guardados = (type(self).objects.filter(pk=self.pk).values(*[c for c, _ in INTERRUPTORES]).first()
                         if self.pk is not None else None)
            for campo, mensaje in INTERRUPTORES:
                if campos is not None and campo not in campos:
                    continue
                valor = getattr(self, campo)
                cambia = bool(valor) if guardados is None else guardados[campo] != valor
                if cambia:
                    raise ValueError(mensaje)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not _autorizado():
            for campo, mensaje in INTERRUPTORES:
                if getattr(self, campo):
                    raise ValueError(mensaje)
        return super().delete(*args, **kwargs)

    @classmethod
    def de(cls):
        """La única fila de ajustes (se crea al pedirla, con todo apagado)."""
        ajustes, _ = cls.objects.get_or_create(pk=1)
        return ajustes

    @classmethod
    def directorio_publico(cls):
        """True solo si el superadmin abrió el directorio. Mirar no escribe: sin fila, está apagado."""
        return bool(cls.objects.filter(publico=True).exists())

    @classmethod
    def registro_comprador_abierto(cls):
        """True solo si el superadmin abrió el registro de compradores. Mirar no escribe: sin fila, está cerrado."""
        return bool(cls.objects.filter(registro_abierto=True).exists())


class FichaMegaQuerySet(models.QuerySet):
    """Bloquea, fuera del servicio, los cambios masivos que tocarían `activo` sin dejar registro."""

    def update(self, **kwargs):
        if 'activo' in kwargs and not _autorizado():
            raise ValueError(MENSAJE_ACTIVO_RESERVADO)
        return super().update(**kwargs)

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        if any(o.activo for o in objs) and not _autorizado():
            raise ValueError(MENSAJE_ACTIVO_RESERVADO)
        return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        if 'activo' in fields and not _autorizado():
            raise ValueError(MENSAJE_ACTIVO_RESERVADO)
        return super().bulk_update(objs, fields, *args, **kwargs)

    def delete(self):
        if not _autorizado() and self.filter(activo=True).exists():
            raise ValueError(MENSAJE_ACTIVO_RESERVADO)
        return super().delete()


class FichaMega(models.Model):
    """Perfil de un negocio en el mega sistema. `activo` solo cambia con `activacion.cambiar()`."""
    empresa = models.OneToOneField('empresas.Empresa', on_delete=models.CASCADE, related_name='ficha_mega')
    activo = models.BooleanField('Activo en el mega sistema', default=False)
    categoria = models.ForeignKey(CategoriaMega, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='fichas', verbose_name='Categoría')
    descripcion_corta = models.CharField('Descripción corta', max_length=120, blank=True)
    # F5: ubicación del LOCAL (dato público del negocio, no del comprador). La edita su dueño; nada de esto es `activo`.
    latitud = models.DecimalField('Latitud', max_digits=9, decimal_places=6, null=True, blank=True,
                                  validators=[MinValueValidator(Decimal('-90')), MaxValueValidator(Decimal('90'))])
    longitud = models.DecimalField('Longitud', max_digits=9, decimal_places=6, null=True, blank=True,
                                   validators=[MinValueValidator(Decimal('-180')), MaxValueValidator(Decimal('180'))])
    actualizado_en = models.DateTimeField(auto_now=True)

    objects = FichaMegaQuerySet.as_manager()

    class Meta:
        verbose_name = 'ficha del mega sistema'
        verbose_name_plural = 'fichas del mega sistema'
        constraints = [
            # La ubicación es el par completo o nada, y siempre dentro del mapa.
            models.CheckConstraint(
                name='ficha_mega_ubicacion_valida',
                condition=(models.Q(latitud__isnull=True, longitud__isnull=True)
                           | models.Q(latitud__isnull=False, longitud__isnull=False,
                                      latitud__gte=-90, latitud__lte=90, longitud__gte=-180, longitud__lte=180)),
            ),
        ]

    @property
    def tiene_ubicacion(self):
        return self.latitud is not None and self.longitud is not None

    def __str__(self):
        return f'Ficha de {self.empresa}'

    def save(self, *args, **kwargs):
        # `activo` solo cambia dentro de `activacion.cambiar`: una ficha nueva nace inactiva y, en una
        # existente, el valor guardado en la base es el que manda (no lo que traiga la instancia).
        campos = kwargs.get('update_fields')
        if (campos is None or 'activo' in campos) and not _autorizado():
            if self._state.adding:
                cambia = bool(self.activo)
            else:
                guardado = type(self).objects.filter(pk=self.pk).values_list('activo', flat=True).first()
                cambia = guardado is not None and guardado != self.activo
            if cambia:
                raise ValueError(MENSAJE_ACTIVO_RESERVADO)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.activo and not _autorizado():
            raise ValueError(MENSAJE_ACTIVO_RESERVADO)
        return super().delete(*args, **kwargs)


class CambioMegaQuerySet(models.QuerySet):
    """El historial no se reescribe ni se borra en masa, ni siquiera desde el servicio."""

    def update(self, **kwargs):
        raise ValueError('El historial del mega sistema no se edita.')

    def bulk_update(self, objs, fields, *args, **kwargs):
        raise ValueError('El historial del mega sistema no se edita.')

    def delete(self):
        raise ValueError('El historial del mega sistema no se borra.')

    def bulk_create(self, objs, *args, **kwargs):
        if not _autorizado():
            raise ValueError(MENSAJE_HISTORIAL_RESERVADO)
        return super().bulk_create(objs, *args, **kwargs)


class CambioMega(models.Model):
    """Registro global de activaciones/desactivaciones de negocios y de aperturas/cierres del directorio y del registro.

    Solo se agrega: no se edita ni se borra.

    Guarda copias del nombre de la empresa y del usuario para que el historial sobreviva a su borrado.
    """
    ACCIONES = [('activar', 'Activar'), ('desactivar', 'Desactivar'),
                ('abrir_directorio', 'Abrir el directorio'), ('cerrar_directorio', 'Cerrar el directorio'),
                ('abrir_registro', 'Abrir el registro de compradores'),
                ('cerrar_registro', 'Cerrar el registro de compradores')]
    ACCIONES_DE_DIRECTORIO = ('abrir_directorio', 'cerrar_directorio')
    ACCIONES_DE_REGISTRO = ('abrir_registro', 'cerrar_registro')
    NOMBRE_DEL_DIRECTORIO = 'Directorio del mega sistema'
    NOMBRE_DEL_REGISTRO = 'Registro de compradores del mega sistema'

    # Los cambios del directorio y del registro no pertenecen a un negocio: `empresa` queda en null y el slug vacío.
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='cambios_mega')
    empresa_nombre = models.CharField('Negocio', max_length=200)
    empresa_slug = models.SlugField('Dirección del negocio', max_length=200, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='cambios_mega')
    usuario_nombre = models.CharField('Quién', max_length=150, blank=True)
    accion = models.CharField('Acción', max_length=20, choices=ACCIONES)
    motivo = models.TextField('Motivo')
    plan_nombre = models.CharField('Plan', max_length=50, blank=True)
    creado = models.DateTimeField('Cuándo', auto_now_add=True, db_index=True)

    objects = CambioMegaQuerySet.as_manager()

    class Meta:
        verbose_name = 'cambio del mega sistema'
        verbose_name_plural = 'cambios del mega sistema'
        ordering = ['-creado', '-id']

    def __str__(self):
        return f'{self.get_accion_display()} {self.empresa_slug}'

    def save(self, *args, **kwargs):
        if self.pk or not self._state.adding:
            raise ValueError('El historial del mega sistema no se edita.')
        if not _autorizado():
            raise ValueError(MENSAJE_HISTORIAL_RESERVADO)
        self.motivo = (self.motivo or '').strip()
        if not self.motivo:
            raise ValidationError({'motivo': 'El motivo es obligatorio.'})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('El historial del mega sistema no se borra.')



class VisitaDia(models.Model):
    """Contador diario de visitas por negocio y origen (F4). Solo cuenta: no guarda IP, cookie ni id de persona.

    Se suma con `visitas.registrar` (un `UPDATE ... SET total = total + 1`, sin leer la fila antes).
    """
    ORIGENES = [('directo', 'Tienda directa'), ('explorar', 'Directorio')]

    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='visitas_mega')
    fecha = models.DateField('Día')
    origen = models.CharField('Origen', max_length=10, choices=ORIGENES)
    total = models.PositiveIntegerField('Visitas', default=0)

    class Meta:
        verbose_name = 'visitas del día'
        verbose_name_plural = 'visitas por día'
        constraints = [
            models.UniqueConstraint(fields=['empresa', 'fecha', 'origen'], name='mega_visita_dia_unica'),
        ]

    def __str__(self):
        return f'{self.empresa_id} {self.fecha} {self.origen}: {self.total}'



class Comprador(models.Model):
    """Cuenta única y global del comprador (F6). NO es `auth.User` ni `clientes.Cliente`/`CuentaCliente`.

    Minimización (LOPDP): sin cédula y sin IP. La cuenta nace inactiva y solo se activa con el código del correo
    (`codigos.verificar`). El código se guarda con hash, vence y se anula con cinco fallos. Eliminar la cuenta (F8)
    anonimiza la fila; por eso el historial de consentimientos la protege del borrado.
    """
    email = models.EmailField('Correo', max_length=254, unique=True)
    nombre = models.CharField('Nombre', max_length=120)
    telefono = models.CharField('Teléfono', max_length=30, blank=True, default='')
    password = models.CharField('Contraseña (hash)', max_length=128)
    verificado_en = models.DateTimeField('Correo verificado', null=True, blank=True)
    activo = models.BooleanField('Activo', default=False)
    creado_en = models.DateTimeField('Creado', auto_now_add=True)
    ultimo_ingreso = models.DateTimeField('Último ingreso', null=True, blank=True)
    eliminado_en = models.DateTimeField('Eliminado', null=True, blank=True)
    # Código de verificación del correo (un solo uso): solo el hash, nunca el código.
    codigo_hash = models.CharField('Hash del código de verificación', max_length=64, blank=True, default='')
    codigo_vence = models.DateTimeField('El código vence', null=True, blank=True)
    intentos_codigo = models.PositiveSmallIntegerField('Intentos fallidos con el código', default=0)

    class Meta:
        verbose_name = 'comprador'
        verbose_name_plural = 'compradores'
        constraints = [
            # El correo siempre en minúsculas: la unicidad no depende de cómo lo escriba cada persona.
            models.CheckConstraint(condition=models.Q(email=Lower('email')), name='mega_comprador_email_minusculas'),
        ]

    def __str__(self):
        return f'Comprador {self.pk}'  # sin correo ni nombre: no deja datos personales en logs ni mensajes

    def save(self, *args, **kwargs):
        self.email = (self.email or '').strip().lower()
        self.nombre = (self.nombre or '').strip()
        super().save(*args, **kwargs)


MENSAJE_CONSENTIMIENTO_FIJO = 'El historial de consentimientos no se edita ni se borra.'


class ConsentimientoCompradorQuerySet(models.QuerySet):
    """Solo se agrega: lo único que puede cambiar es `revocado_en`; nada se borra en masa."""

    def update(self, **kwargs):
        if set(kwargs) != {'revocado_en'}:
            raise ValueError(MENSAJE_CONSENTIMIENTO_FIJO)
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        if list(fields) != ['revocado_en']:
            raise ValueError(MENSAJE_CONSENTIMIENTO_FIJO)
        return super().bulk_update(objs, fields, *args, **kwargs)

    def delete(self):
        raise ValueError(MENSAJE_CONSENTIMIENTO_FIJO)


class VinculoComprador(models.Model):
    """Enlace voluntario de un comprador con SU cuenta en UN negocio (F7). ES el registro del consentimiento por negocio.

    La `CuentaCliente` sigue siendo del negocio (sus pedidos y facturas se conservan aunque el vínculo se revoque).
    `empresa` es una copia de `cuenta.empresa` para filtrar sin joins; `save()` la fuerza, así nunca discrepan.
    Revocar marca `revocado_en` (no se borra); reactivarlo con el mismo comprador reutiliza la misma fila.
    Una cuenta de negocio solo se vincula a UN comprador, para siempre (1-1).

    Evidencia de consentimiento: si el superadmin borra el negocio o el negocio borra la cuenta, el vínculo y su
    consentimiento NO se borran (`SET_NULL`): conservan la fecha y una copia del nombre y la dirección del negocio
    (`empresa_nombre`, `empresa_slug`, tomadas al crear el vínculo), y `megasistema.signals` los marca como revocados
    en el momento del borrado. Borrar el negocio nunca se bloquea.
    """
    comprador = models.ForeignKey(Comprador, on_delete=models.PROTECT, related_name='vinculos')
    cuenta = models.OneToOneField('clientes.CuentaCliente', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='vinculo_comprador')
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='vinculos_compradores')
    empresa_nombre = models.CharField('Negocio (copia)', max_length=200, blank=True, default='')
    empresa_slug = models.SlugField('Dirección del negocio (copia)', max_length=200, blank=True, default='')
    creado_en = models.DateTimeField('Creado', auto_now_add=True)
    revocado_en = models.DateTimeField('Revocado', null=True, blank=True)

    class Meta:
        verbose_name = 'vínculo de comprador'
        verbose_name_plural = 'vínculos de compradores'
        constraints = [
            # Un solo vínculo vigente por comprador y negocio.
            models.UniqueConstraint(fields=['comprador', 'empresa'], condition=models.Q(revocado_en__isnull=True),
                                    name='mega_vinculo_vigente_unico'),
        ]

    def __str__(self):
        return f'Vínculo {self.pk}'

    def save(self, *args, **kwargs):
        if self._state.adding and self.cuenta_id:
            negocio = self.cuenta.empresa  # la copia no puede discrepar de la cuenta
            self.empresa = negocio
            self.empresa_nombre, self.empresa_slug = negocio.nombre[:200], negocio.slug[:200]
        super().save(*args, **kwargs)


class ConsentimientoComprador(models.Model):
    """Consentimiento demostrable del comprador, por finalidad (F6/F7, LOPDP). Solo se agrega; revocar marca la fecha.

    Guarda la finalidad, la versión del texto aceptado y la fecha. No guarda IP (decisión de minimización: la prueba
    es la cuenta con correo verificado, la versión y la fecha). `enlace_negocio` va siempre ligado a su
    `VinculoComprador` (uno por negocio); `terminos_plataforma`, nunca. Usar `megasistema.consentimientos`.
    """
    TERMINOS_PLATAFORMA = 'terminos_plataforma'
    ENLACE_NEGOCIO = 'enlace_negocio'
    FINALIDADES = [(TERMINOS_PLATAFORMA, 'Términos y política de privacidad de la plataforma'),
                   (ENLACE_NEGOCIO, 'Compartir nombre, correo y teléfono con un negocio')]

    comprador = models.ForeignKey(Comprador, on_delete=models.PROTECT, related_name='consentimientos')
    finalidad = models.CharField('Finalidad', max_length=30, choices=FINALIDADES)
    vinculo = models.ForeignKey(VinculoComprador, on_delete=models.PROTECT, null=True, blank=True,
                                related_name='consentimientos')
    version = models.CharField('Versión del texto', max_length=20)
    otorgado_en = models.DateTimeField('Otorgado', default=timezone.now)
    revocado_en = models.DateTimeField('Revocado', null=True, blank=True)

    objects = ConsentimientoCompradorQuerySet.as_manager()

    class Meta:
        verbose_name = 'consentimiento de comprador'
        verbose_name_plural = 'consentimientos de compradores'
        ordering = ['-otorgado_en', '-id']
        indexes = [models.Index(fields=['comprador', 'finalidad'], name='mega_consent_comp_fin_idx')]
        constraints = [
            # Un solo consentimiento vigente por persona y finalidad sin vínculo (los términos)...
            models.UniqueConstraint(fields=['comprador', 'finalidad'],
                                    condition=models.Q(revocado_en__isnull=True, vinculo__isnull=True),
                                    name='mega_consent_vigente_unico'),
            # ...y uno por vínculo (un negocio). Protege contra dos envíos simultáneos.
            models.UniqueConstraint(fields=['vinculo'],
                                    condition=models.Q(revocado_en__isnull=True, vinculo__isnull=False),
                                    name='mega_consent_enlace_vigente_unico'),
            # El enlace siempre lleva su vínculo; los términos nunca.
            models.CheckConstraint(
                condition=(models.Q(finalidad='enlace_negocio', vinculo__isnull=False)
                           | (~models.Q(finalidad='enlace_negocio') & models.Q(vinculo__isnull=True))),
                name='mega_consent_vinculo_segun_finalidad'),
        ]

    def __str__(self):
        return f'{self.finalidad} del comprador {self.comprador_id}'

    def save(self, *args, **kwargs):
        if self.pk and list(kwargs.get('update_fields') or []) != ['revocado_en']:
            raise ValueError(MENSAJE_CONSENTIMIENTO_FIJO)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(MENSAJE_CONSENTIMIENTO_FIJO)
