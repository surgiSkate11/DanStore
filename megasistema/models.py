"""Mega sistema F1: categorías cortas, interruptor del directorio, ficha por negocio y registro de cambios.

Todas las tablas del mega viven aquí (plan §2.1): ninguna migración en `empresas`, `ventas` ni `clientes`.
El estado `FichaMega.activo` solo debe cambiar con `activacion.cambiar()`, que además agrega el `CambioMega`.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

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
    """Bloquea, fuera del servicio, los cambios masivos que abrirían o cerrarían el directorio sin dejar registro."""

    def update(self, **kwargs):
        if 'publico' in kwargs and not _autorizado():
            raise ValueError(MENSAJE_PUBLICO_RESERVADO)
        return super().update(**kwargs)

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        if any(o.publico for o in objs) and not _autorizado():
            raise ValueError(MENSAJE_PUBLICO_RESERVADO)
        return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        if 'publico' in fields and not _autorizado():
            raise ValueError(MENSAJE_PUBLICO_RESERVADO)
        return super().bulk_update(objs, fields, *args, **kwargs)

    def delete(self):
        # Borrar la fila abierta cerraría el directorio sin registro.
        if not _autorizado() and self.filter(publico=True).exists():
            raise ValueError(MENSAJE_PUBLICO_RESERVADO)
        return super().delete()


class AjustesMega(models.Model):
    """Interruptor de lanzamiento (una sola fila). `publico` nace en False y solo cambia con `activacion.cambiar_directorio()`."""
    publico = models.BooleanField('Directorio público', default=False,
                                  help_text='Apagado = piloto cerrado: el directorio no se muestra al público.')
    actualizado_en = models.DateTimeField(auto_now=True)

    objects = AjustesMegaQuerySet.as_manager()

    class Meta:
        verbose_name = 'ajustes del mega sistema'
        verbose_name_plural = 'ajustes del mega sistema'

    def __str__(self):
        return 'Ajustes del mega sistema'

    def save(self, *args, **kwargs):
        # `publico` solo cambia dentro de `activacion.cambiar_directorio`: una fila nueva nace cerrada y, si la
        # fila ya existe (aunque la instancia sea nueva con la misma pk), el valor guardado en la base es el que manda.
        campos = kwargs.get('update_fields')
        if (campos is None or 'publico' in campos) and not _autorizado():
            guardado = (type(self).objects.filter(pk=self.pk).values_list('publico', flat=True).first()
                        if self.pk is not None else None)
            cambia = bool(self.publico) if guardado is None else guardado != self.publico
            if cambia:
                raise ValueError(MENSAJE_PUBLICO_RESERVADO)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.publico and not _autorizado():
            raise ValueError(MENSAJE_PUBLICO_RESERVADO)
        return super().delete(*args, **kwargs)

    @classmethod
    def de(cls):
        """La única fila de ajustes (se crea al pedirla, con el directorio apagado)."""
        ajustes, _ = cls.objects.get_or_create(pk=1)
        return ajustes

    @classmethod
    def directorio_publico(cls):
        """True solo si el superadmin abrió el directorio. Mirar no escribe: sin fila, está apagado."""
        return bool(cls.objects.filter(publico=True).exists())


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
    actualizado_en = models.DateTimeField(auto_now=True)

    objects = FichaMegaQuerySet.as_manager()

    class Meta:
        verbose_name = 'ficha del mega sistema'
        verbose_name_plural = 'fichas del mega sistema'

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
    """Registro global de activaciones/desactivaciones de negocios y de aperturas/cierres del directorio.

    Solo se agrega: no se edita ni se borra.

    Guarda copias del nombre de la empresa y del usuario para que el historial sobreviva a su borrado.
    """
    ACCIONES = [('activar', 'Activar'), ('desactivar', 'Desactivar'),
                ('abrir_directorio', 'Abrir el directorio'), ('cerrar_directorio', 'Cerrar el directorio')]
    ACCIONES_DE_DIRECTORIO = ('abrir_directorio', 'cerrar_directorio')
    NOMBRE_DEL_DIRECTORIO = 'Directorio del mega sistema'

    # Los cambios del directorio no pertenecen a un negocio: `empresa` queda en null y el slug vacío.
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
