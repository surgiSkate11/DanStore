"""Cupones de la tienda (referidos R0b, S9): un cupón es de UNA empresa y de UNA cuenta de cliente.

El token y el código corto se guardan cifrados (para mostrárselos a su dueño) y con su hash SHA-256 para
buscarlos. Los cupones se crean y se canjean SOLO con `cupones.servicio`, que mantiene estas reglas.
"""
from django.contrib.auth.models import User
from django.core import signing
from django.db import models
from django.utils import timezone

from empresas.fields import EncryptedTextField

SAL_QR = 'cupones.qr'


class Cupon(models.Model):
    ORIGENES = [('referido', 'Premio de referidos'), ('manual', 'Otorgado por el negocio')]
    TIPOS = [('productos', 'Productos'), ('descuento_fijo', 'Descuento fijo'), ('descuento_pct', 'Descuento en porcentaje')]
    ESTADOS = [('disponible', 'Disponible'), ('canjeado', 'Canjeado'), ('vencido', 'Vencido'), ('anulado', 'Anulado')]
    CANALES = [('caja', 'En caja'), ('online', 'En la tienda en línea')]

    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='cupones')
    cuenta = models.ForeignKey('clientes.CuentaCliente', on_delete=models.PROTECT, related_name='cupones')
    origen = models.CharField(max_length=10, choices=ORIGENES)
    descripcion = models.CharField('Descripción', max_length=200)
    tipo = models.CharField(max_length=15, choices=TIPOS)
    valor = models.DecimalField(max_digits=10, decimal_places=2, default=0)  # 0 si es de productos
    reglas = models.JSONField('Reglas al emitir', default=dict, blank=True)  # copia de las condiciones del premio
    estado = models.CharField(max_length=10, choices=ESTADOS, default='disponible', db_index=True)
    vence_en = models.DateTimeField('Vence')
    creado_en = models.DateTimeField(auto_now_add=True)
    creado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    canjeado_en = models.DateTimeField(null=True, blank=True)
    canjeado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    canal_canje = models.CharField(max_length=10, choices=CANALES, blank=True, default='')
    # R2b (S9): el pedido de la tienda en el que se canjeó en línea (vacío si se canjeó en caja o sigue disponible).
    venta = models.ForeignKey('ventas.Venta', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='cupones_canjeados')
    anulado_motivo = models.CharField(max_length=200, blank=True, default='')
    recordatorios_enviados = models.PositiveSmallIntegerField(default=0)
    ultimo_recordatorio_en = models.DateTimeField(null=True, blank=True)
    # R2a (S10): cuándo vio el cliente el aviso «Ganaste un premio» en Mi cuenta (se muestra una sola vez).
    aviso_visto_en = models.DateTimeField(null=True, blank=True)
    # Clave externa genérica para emitir una sola vez, p. ej. «referido:<nivel>:<ciclo>». Vacía en los manuales.
    origen_id = models.CharField(max_length=120, blank=True, default='')
    token = EncryptedTextField()
    codigo_corto = EncryptedTextField()
    token_hash = models.CharField(max_length=64, unique=True)
    codigo_hash = models.CharField(max_length=64)

    class Meta:
        verbose_name = 'cupón'
        verbose_name_plural = 'cupones'
        ordering = ['-creado_en', '-id']
        constraints = [
            models.UniqueConstraint(fields=['empresa', 'codigo_hash'], name='cupones_codigo_unico_por_empresa'),
            models.UniqueConstraint(fields=['empresa', 'origen_id'], condition=~models.Q(origen_id=''),
                                    name='cupones_origen_id_unico_por_empresa'),
        ]

    def __str__(self):
        return f'{self.descripcion} ({self.get_estado_display()})'

    @property
    def estado_efectivo(self):
        """Un cupón disponible cuya fecha ya pasó se muestra vencido aunque nadie lo haya marcado aún."""
        if self.estado == 'disponible' and self.vence_en <= timezone.now():
            return 'vencido'
        return self.estado

    @property
    def estado_texto(self):
        return dict(self.ESTADOS)[self.estado_efectivo]

    @property
    def codigo_enmascarado(self):
        """El código corto tapado salvo sus 2 últimas letras: sirve para reconocer el cupón sin revelarlo. Nunca el token."""
        codigo = self.codigo_corto or ''
        return '•' * max(len(codigo) - 2, 0) + codigo[-2:]

    @property
    def payload_qr(self):
        """Lo que va dentro del QR: solo el token, firmado. Sin nombres, precios ni datos personales."""
        return signing.dumps({'t': self.token}, salt=SAL_QR, compress=False)


class CuponProducto(models.Model):
    cupon = models.ForeignKey(Cupon, on_delete=models.CASCADE, related_name='productos')
    producto = models.ForeignKey('productos.Producto', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    nombre = models.CharField(max_length=200)  # copia: el cupón sigue legible si el producto se borra
    cantidad = models.PositiveIntegerField(default=1)

    def __str__(self):
        return f'{self.cantidad} × {self.nombre}'
