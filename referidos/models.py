"""Programa de referidos de la empresa (R1a, S3): estado, parámetros y niveles de premio.

Hay UN programa por empresa. Los niveles se reemplazan al guardar (`referidos.configuracion`); los premios ya
ganados NO dependen de ellos porque cada cupón guarda una copia de las reglas al emitirse (R1b).
"""
from django.db import IntegrityError, models, transaction

from .textos import texto_vista_previa

MAX_NIVELES = 6
EVENTOS = [('verificacion', 'El referido verificó su cuenta'),
           ('primera_compra', 'El referido hizo su primera compra confirmada')]
TIPOS_PREMIO = [('productos', 'Productos (combo)'), ('descuento_fijo', 'Descuento fijo'),
                ('descuento_pct', 'Descuento en porcentaje')]  # mismos tipos que cupones.Cupon


class ProgramaReferidos(models.Model):
    ESTADOS = [('activo', 'Activo'), ('pausado', 'Pausado'), ('terminado', 'Terminado')]

    empresa = models.OneToOneField('empresas.Empresa', on_delete=models.CASCADE, related_name='programa_referidos')
    estado = models.CharField(max_length=10, choices=ESTADOS, default='pausado')
    referidos_por_dia = models.PositiveSmallIntegerField('Referidos por día y por referidor', default=5)
    premios_por_mes = models.PositiveIntegerField('Tope mensual de premios (0 = sin tope)', default=50)
    dias_liberacion = models.PositiveSmallIntegerField('Días de espera antes de liberar un premio', default=2)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'programa de referidos'
        verbose_name_plural = 'programas de referidos'

    def __str__(self):
        return f'Referidos de {self.empresa} ({self.get_estado_display()})'

    @classmethod
    def de(cls, empresa):
        """El programa de la empresa; nace pausado la primera vez (nunca hay dos por una carrera)."""
        try:
            with transaction.atomic():
                return cls.objects.get_or_create(empresa=empresa)[0]
        except IntegrityError:
            return cls.objects.get(empresa=empresa)


class NivelReferido(models.Model):
    programa = models.ForeignKey(ProgramaReferidos, on_delete=models.CASCADE, related_name='niveles')
    orden = models.PositiveSmallIntegerField()  # 1..MAX_NIVELES
    nombre = models.CharField(max_length=80)
    evento = models.CharField(max_length=15, choices=EVENTOS)
    cantidad = models.PositiveIntegerField()  # referidos que hay que lograr (o «cada N» si es repetible)
    tipo_premio = models.CharField(max_length=15, choices=TIPOS_PREMIO)
    valor = models.DecimalField(max_digits=10, decimal_places=2, default=0)  # 0 si el premio es de productos
    vigencia_dias = models.PositiveSmallIntegerField(default=30)
    repetible = models.BooleanField(default=False)
    limite_mes = models.PositiveIntegerField(default=0)  # premios de este nivel por mes (0 = sin límite)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ['orden']
        constraints = [models.UniqueConstraint(fields=['programa', 'orden'], name='referidos_nivel_orden_unico')]

    def __str__(self):
        return f'Nivel {self.orden}: {self.nombre}'

    @property
    def vista_previa(self):
        """Cómo lo ve el cliente (usa los productos ya cargados con prefetch_related si los hay)."""
        return texto_vista_previa(
            evento=self.evento, cantidad=self.cantidad, tipo_premio=self.tipo_premio, valor=self.valor,
            vigencia_dias=self.vigencia_dias, repetible=self.repetible,
            productos=[(p.nombre, p.cantidad) for p in self.productos.all()])


class NivelProductoPremio(models.Model):
    nivel = models.ForeignKey(NivelReferido, on_delete=models.CASCADE, related_name='productos')
    producto = models.ForeignKey('productos.Producto', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    nombre = models.CharField(max_length=200)  # copia: el nivel sigue legible si el producto se borra
    cantidad = models.PositiveIntegerField(default=1)

    def __str__(self):
        return f'{self.cantidad} × {self.nombre}'


class Referido(models.Model):
    """Una persona que llegó por invitación (o por el código en caja) de un cliente de la misma empresa (R1b, S5, S6).

    Un referido solo tiene un referidor y no se cambia (`OneToOne`). Los contadores de los niveles se DERIVAN de estas
    filas (nunca se suman aparte): `verificado_en` y `primera_compra_venta` son los hechos que se cuentan.
    """
    ORIGENES = [('invitacion', 'Enlace de invitación'), ('caja', 'Código en caja')]
    ESTADOS = [('valido', 'Válido'), ('en_revision', 'En revisión'), ('rechazado', 'Rechazado')]

    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='referidos')
    referidor = models.ForeignKey('clientes.CuentaCliente', on_delete=models.CASCADE, related_name='referidos_hechos')
    referido = models.OneToOneField('clientes.CuentaCliente', on_delete=models.CASCADE, related_name='referido_por')
    origen = models.CharField(max_length=10, choices=ORIGENES)
    creado_en = models.DateTimeField(auto_now_add=True)
    verificado_en = models.DateTimeField(null=True, blank=True)
    primera_compra_venta = models.ForeignKey('ventas.Venta', on_delete=models.SET_NULL, null=True, blank=True,
                                             related_name='+')
    primera_compra_en = models.DateTimeField(null=True, blank=True)
    estado = models.CharField(max_length=12, choices=ESTADOS, default='valido', db_index=True)
    motivo = models.CharField(max_length=200, blank=True, default='')
    huella = models.CharField(max_length=64, blank=True, default='')  # hash de IP + navegador, nunca el dato crudo
    # R3: quién y cuándo resolvió la revisión manual (el motivo original se conserva como historial).
    revisado_en = models.DateTimeField(null=True, blank=True)
    revisado_por = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        verbose_name = 'referido'
        verbose_name_plural = 'referidos'
        ordering = ['-creado_en', '-id']
        indexes = [models.Index(fields=['empresa', 'referidor', 'estado'])]

    def __str__(self):
        return f'{self.referido_id} referido por {self.referidor_id} ({self.get_estado_display()})'
