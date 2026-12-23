"""Reseñas de la tienda online (P3, S1): una por pedido completado, ligada a la cuenta del cliente y a la venta.

Cuelga de `CuentaCliente` (no de un perfil global) para poder pasarla a un perfil de comprador con una
migración más adelante (S3). La empresa se guarda también aquí para filtrar siempre por empresa sin joins.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

ESTRELLAS_MIN = 1
ESTRELLAS_MAX = 5
MAX_COMENTARIO = 1000


class Resena(models.Model):
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='resenas',
                                verbose_name='Empresa')
    cuenta = models.ForeignKey('clientes.CuentaCliente', on_delete=models.CASCADE, related_name='resenas',
                               verbose_name='Cuenta del cliente')
    # OneToOne = una sola reseña por pedido (lo garantiza la base de datos, no solo la vista).
    venta = models.OneToOneField('ventas.Venta', on_delete=models.CASCADE, related_name='resena',
                                 verbose_name='Pedido')
    estrellas = models.PositiveSmallIntegerField(
        'Estrellas', validators=[MinValueValidator(ESTRELLAS_MIN), MaxValueValidator(ESTRELLAS_MAX)])
    comentario = models.CharField('Comentario', max_length=MAX_COMENTARIO, blank=True, default='')
    # Se publica al instante; el dueño la oculta (y la vuelve a mostrar) sin borrarla.
    visible = models.BooleanField('Visible en la tienda', default=True)
    creada = models.DateTimeField('Creada', auto_now_add=True)
    actualizada = models.DateTimeField('Actualizada', auto_now=True)

    class Meta:
        verbose_name = 'reseña'
        verbose_name_plural = 'reseñas'
        ordering = ['-creada', '-id']
        constraints = [
            models.CheckConstraint(condition=models.Q(estrellas__gte=ESTRELLAS_MIN, estrellas__lte=ESTRELLAS_MAX),
                                   name='resenas_estrellas_de_1_a_5'),
        ]
        indexes = [models.Index(fields=['empresa', 'visible', '-creada'], name='resenas_empresa_visible_idx')]

    def __str__(self):
        return f'{self.estrellas}★ · {self.venta.numero_factura}'

    @property
    def nombre_de_pila(self):
        """Lo único del cliente que ve el público: su primer nombre."""
        partes = (self.cuenta.nombre or '').split()
        return partes[0] if partes else 'Cliente'
