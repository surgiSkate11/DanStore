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
MENSAJE_HISTORIAL_RESERVADO = 'El historial del mega sistema solo se agrega desde la activación de un negocio.'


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


class AjustesMega(models.Model):
    """Interruptor de lanzamiento (una sola fila). F1 no expone el directorio: `publico` nace en False."""
    publico = models.BooleanField('Directorio público', default=False,
                                  help_text='Apagado = piloto cerrado: el directorio no se muestra al público.')
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ajustes del mega sistema'
        verbose_name_plural = 'ajustes del mega sistema'

    def __str__(self):
        return 'Ajustes del mega sistema'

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
    """Registro global de activaciones y desactivaciones. Solo se agrega: no se edita ni se borra.

    Guarda copias del nombre de la empresa y del usuario para que el historial sobreviva a su borrado.
    """
    ACCIONES = [('activar', 'Activar'), ('desactivar', 'Desactivar')]

    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='cambios_mega')
    empresa_nombre = models.CharField('Negocio', max_length=200)
    empresa_slug = models.SlugField('Dirección del negocio', max_length=200)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='cambios_mega')
    usuario_nombre = models.CharField('Quién', max_length=150, blank=True)
    accion = models.CharField('Acción', max_length=12, choices=ACCIONES)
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

