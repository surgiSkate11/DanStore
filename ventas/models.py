import os
import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone
from django.db import transaction
from productos.models import Producto
from empresas.models import Empresa, HorarioAtencion
from clientes.models import Cliente


CENTAVO = Decimal('0.01')
# Venta.subtotal, iva, descuento, envio, otros_gastos y total son DecimalField(max_digits=10, decimal_places=2).
MONTO_MAXIMO = Decimal('99999999.99')
MENSAJE_TOTAL_MAXIMO = 'El total de la venta no puede superar $99,999,999.99.'
# Regla única de ingresos (S3, L28 "cuando se cobra"): una venta cuenta en ingresos, conteos, rankings, exportaciones,
# clientes y sorteos desde que se cobra. Un pedido sin pagar (`pendiente_pago`) o anulado no cuenta. Todo el sistema
# importa estas constantes; los listados siguen mostrando todas las ventas.
ESTADOS_COBRADOS = ('pagado', 'en_preparacion', 'listo', 'en_camino', 'completada')
ESTADOS_NO_COBRADOS = ('pendiente_pago', 'anulada')
MENSAJE_DIRECCION_DOMICILIO = 'La dirección es obligatoria para la entrega a domicilio.'
MENSAJE_EFECTIVO_SOLO_RETIRO = (
    'El pago en efectivo solo está disponible para retiro; con entrega a domicilio se paga por transferencia.'
)
MENSAJE_ENTREGA_OBLIGATORIA = 'Elige la fecha y hora de entrega.'
MENSAJE_ENTREGA_PASADA = 'La fecha y hora de entrega ya pasó.'
MENSAJE_CERRADO_AHORA = 'El negocio está cerrado ahora. Programa tu entrega para cuando abra.'
# Canales cuyo pedido se entrega más tarde y por eso exige fecha y hora (S15); el mostrador vende en el momento.
CANALES_PEDIDO = ('tienda', 'whatsapp')


def redondear_dinero(valor):
    """Redondea a centavos con ROUND_HALF_UP (0.045 -> 0.05)."""
    return Decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


# Extensiones que puede llevar un comprobante guardado (las fija el formato verificado con Pillow).
EXTENSIONES_COMPROBANTE = {'.jpg', '.png', '.webp'}


# Tienda T5 (S7): consumidor final según el SRI (13 nueves) y su tope por venta (Reglamento de Comprobantes, art. 19).
CONSUMIDOR_FINAL_SRI = '9999999999999'
RUC_CONSUMIDOR_FINAL = '9999999999'  # valor viejo de fábrica (10 nueves)
RUCS_CONSUMIDOR_FINAL = (RUC_CONSUMIDOR_FINAL, CONSUMIDOR_FINAL_SRI)
TOPE_CONSUMIDOR_FINAL = Decimal('50.00')
MENSAJE_TOPE_CONSUMIDOR_FINAL = 'Para compras de más de $50 se necesita la cédula o el RUC del cliente.'


def es_consumidor_final(identificacion):
    """True para el consumidor final: solo nueves (10 dígitos, el valor viejo, o 13, el del SRI)."""
    valor = (identificacion or '').strip()
    return len(valor) in (10, 13) and set(valor) == {'9'}


def solo_nueves(identificacion):
    """True si la identificación son solo nueves de cualquier largo (consumidor final o un intento de evadir el tope)."""
    valor = (identificacion or '').strip()
    return bool(valor) and set(valor) == {'9'}


def validar_tope_consumidor_final(venta):
    """Una sola regla para mostrador y tienda (S8): más de $50 exige identificar al cliente."""
    identificacion = venta.ruc_cliente or getattr(venta.cliente, 'ruc_cedula', '')
    if venta.total > TOPE_CONSUMIDOR_FINAL and (es_consumidor_final(identificacion) or solo_nueves(identificacion)):
        raise ValidationError(MENSAJE_TOPE_CONSUMIDOR_FINAL)


class VentaQuerySet(models.QuerySet):
    """Lote 3c (S5): el borrado masivo tampoco borra facturas (salvo las de la sincronización de Sheets)."""

    def delete(self):
        if self.exclude(origen='sheets').exists():
            raise ValidationError("Las facturas no se borran: para deshacer una venta, anúlala.")
        return super().delete()


class DetalleVentaQuerySet(models.QuerySet):
    def delete(self):
        if self.exclude(venta__origen='sheets').exists():
            raise ValidationError("Las facturas no se borran: para deshacer una venta, anúlala.")
        return super().delete()


class Venta(models.Model):
    """Modelo de ventas/facturas - Solo se crean cuando hay pago"""
    objects = VentaQuerySet.as_manager()

    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name='ventas')
    
    # CAMBIO 3.1: Numeración oficial
    numero_factura = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="Número de factura"
    )
    
    # CAMBIO 3.1: Método de pago
    METODO_PAGO = [
        ('efectivo', 'Efectivo'),
        ('transferencia', 'Transferencia'),
        ('tarjeta', 'Tarjeta'),
        ('otro', 'Otro'),
    ]
    metodo_pago = models.CharField(
        max_length=20,
        choices=METODO_PAGO,
        default='efectivo',
        verbose_name="Método de pago"
    )
    
    # CAMBIO 3.1: RUC/cédula fiscal
    ruc_cliente = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="RUC / Cédula del cliente"
    )
    nombre_cliente = models.CharField(
        max_length=200,
        blank=True,
        default='',
        verbose_name='Nombre del cliente'
    )
    
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name='ventas', verbose_name="Cliente")
    fecha = models.DateTimeField(default=timezone.now, verbose_name="Fecha de venta")
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Subtotal")
    iva = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="IVA")
    porcentaje_iva = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="Porcentaje de IVA aplicado",
        validators=[
            MinValueValidator(0, message="El porcentaje de IVA no puede ser negativo."),
            MaxValueValidator(30, message="El porcentaje de IVA no puede ser mayor a 30."),
        ],
        help_text="Se guarda al facturar. Vacío en ventas antiguas cuyo porcentaje no se conoce.",
    )
    descuento = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Descuento")
    envio = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Costo de envío")
    # Tienda T4a: zona elegida (su tarifa se copia en `envio`) y cuenta del cliente de la tienda.
    zona_envio = models.ForeignKey('empresas.ZonaEnvio', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='pedidos', verbose_name="Zona de envío")
    cuenta_cliente = models.ForeignKey('clientes.CuentaCliente', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='pedidos', verbose_name="Cuenta del cliente en la tienda")
    # Tienda T5: a quién y cuándo se envió la factura por correo (vacío: no se envió).
    factura_enviada_a = models.EmailField("Factura enviada a", blank=True, default='')
    factura_enviada_en = models.DateTimeField("Factura enviada el", null=True, blank=True)
    otros_gastos = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Otros gastos")
    descripcion_otros = models.CharField(max_length=200, blank=True, verbose_name="Descripción otros gastos")
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Total")
    notas = models.TextField(blank=True, verbose_name="Notas de la venta")
    token_envio = models.UUIDField(
        null=True, blank=True, editable=False, verbose_name="Token de envío",
        help_text="Lo genera la pantalla de venta; evita crear dos ventas por un envío repetido.",
    )
    
    ORIGEN_CHOICES = [
        ('sistema', 'Sistema / Manual'),
        ('sheets', 'Google Sheets'),
    ]
    origen = models.CharField(
        max_length=20, choices=ORIGEN_CHOICES, default='sistema', verbose_name="Origen"
    )
    
    ESTADO_CHOICES = [
        ('completada', 'Completada'),
        ('anulada', 'Anulada'),
        # Pedidos de la tienda (Sprint 1, S3). `completada` equivale a "entregado" y `anulada` a "cancelado";
        # así los reportes que filtran por esos dos estados no cambian.
        ('pendiente_pago', 'Pendiente de pago'),
        ('pagado', 'Pagado'),
        ('en_preparacion', 'En preparación'),
        ('listo', 'Listo'),
        ('en_camino', 'En camino'),  # Tienda T4b: solo pedidos a domicilio
    ]
    estado = models.CharField(
        max_length=20, choices=ESTADO_CHOICES, default='completada', verbose_name="Estado"
    )

    # Pedidos de la tienda (Sprint 1, S2). Las ventas de mostrador conservan los valores por defecto.
    CANAL_CHOICES = [
        ('mostrador', 'Mostrador'),
        ('tienda', 'Tienda en línea'),
        ('whatsapp', 'WhatsApp'),
    ]
    canal = models.CharField(
        max_length=20, choices=CANAL_CHOICES, default='mostrador', verbose_name="Canal"
    )
    TIPO_ENTREGA_CHOICES = [
        ('retiro', 'Retiro en el local'),
        ('domicilio', 'Entrega a domicilio'),
    ]
    tipo_entrega = models.CharField(
        max_length=20, choices=TIPO_ENTREGA_CHOICES, default='retiro', verbose_name="Tipo de entrega"
    )
    fecha_hora_entrega = models.DateTimeField(
        null=True, blank=True, verbose_name="Fecha y hora de entrega",
        help_text="Obligatoria en pedidos (tienda y WhatsApp); la venta de mostrador no la usa.",
    )
    # P2 T2 (S3): el cliente con cuenta puede pedir «Lo antes posible» (sin fecha) en vez de programar la entrega.
    entrega_lo_antes_posible = models.BooleanField(
        default=False, verbose_name="Entrega lo antes posible",
        help_text="Si está marcada, el pedido no tiene fecha y hora programadas: se entrega apenas esté listo.",
    )
    telefono_contacto = models.CharField(max_length=30, blank=True, default='', verbose_name="Teléfono de contacto")
    direccion_entrega = models.TextField(
        blank=True, default='', verbose_name="Dirección de entrega",
        help_text="Obligatoria solo para entrega a domicilio.",
    )
    token = models.UUIDField(
        default=uuid.uuid4, unique=True, editable=False, verbose_name="Token del pedido",
        help_text="Identifica la página pública del pedido; nunca se usa el id numérico.",
    )
    
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name="Creado")
    actualizado_en = models.DateTimeField(auto_now=True, verbose_name="Actualizado")
    
    class Meta:
        verbose_name = "Venta"
        verbose_name_plural = "Ventas"
        ordering = ['-fecha', '-creado_en']
        unique_together = ('empresa', 'numero_factura')
        constraints = [
            models.UniqueConstraint(
                fields=['empresa', 'token_envio'],
                condition=models.Q(token_envio__isnull=False),
                name='venta_token_envio_unico_por_empresa',
            ),
        ]
    
    def __str__(self):
        return f"Factura {self.numero_factura} - {self.cliente.nombre} - ${self.total}"
    
    def clean(self):
        super().clean()
        errores = {}
        if self.tipo_entrega == 'domicilio':
            if not (self.direccion_entrega or '').strip():
                errores['direccion_entrega'] = MENSAJE_DIRECCION_DOMICILIO
            if self.metodo_pago == 'efectivo':
                errores['metodo_pago'] = MENSAJE_EFECTIVO_SOLO_RETIRO
        if self.canal in CANALES_PEDIDO:
            mensaje = self._error_de_entrega()
            if mensaje:
                errores['fecha_hora_entrega'] = mensaje
        if errores:
            raise ValidationError(errores)

    def _error_de_entrega(self):
        """Mensaje de error de la fecha y hora de entrega de un pedido (S15); None si es válida.

        Mismo día y días futuros se aceptan; la regla del horario vive en HorarioAtencion.
        """
        if self.entrega_lo_antes_posible:  # P2 T2: sin fecha; solo vale si el negocio atiende ahora
            return None if HorarioAtencion.esta_abierto(self.empresa, timezone.now()) else MENSAJE_CERRADO_AHORA
        entrega = self.fecha_hora_entrega
        if entrega is None:
            return MENSAJE_ENTREGA_OBLIGATORIA
        if timezone.is_naive(entrega):
            entrega = timezone.make_aware(entrega)
        if entrega < timezone.now():
            return MENSAJE_ENTREGA_PASADA
        return HorarioAtencion.validar_entrega(self.empresa, entrega)

    MENSAJE_VENTA_ANULADA = "Una venta anulada no se puede modificar."
    MENSAJE_CAMPOS_FIJOS = ("El número de factura, la empresa, el cliente y el IVA de una venta emitida "
                            "no se pueden cambiar.")
    MENSAJE_SIN_BORRADO = "Las facturas no se borran: para deshacer una venta, anúlala."

    def _error_de_inmutabilidad(self):
        """Lote 3c (S5): una factura emitida conserva sus datos fijos y una anulada no cambia."""
        if not self.pk:
            return None
        guardada = Venta.objects.filter(pk=self.pk).values(
            'numero_factura', 'empresa_id', 'cliente_id', 'porcentaje_iva', 'estado').first()
        if guardada is None:
            return None
        if guardada['estado'] == 'anulada':
            return self.MENSAJE_VENTA_ANULADA
        cambios = [
            guardada['numero_factura'] and self.numero_factura != guardada['numero_factura'],
            self.empresa_id != guardada['empresa_id'],
            self.cliente_id != guardada['cliente_id'],
            guardada['porcentaje_iva'] is not None and self.porcentaje_iva != guardada['porcentaje_iva'],
        ]
        return self.MENSAJE_CAMPOS_FIJOS if any(cambios) else None

    def save(self, *args, **kwargs):
        """Generar número de factura antes de guardar"""
        error = self._error_de_inmutabilidad()
        if error:
            raise ValidationError(error)
        if not self.numero_factura:
            self.numero_factura = self._generar_numero()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # Las facturas sincronizadas desde Google Sheets las administra la propia sincronización.
        if self.origen != 'sheets':
            raise ValidationError(self.MENSAJE_SIN_BORRADO)
        return super().delete(*args, **kwargs)
    
    def _generar_numero(self):
        with transaction.atomic():
            # Se bloquea primero la fila de la empresa: bloquear solo la última venta no serializa dos
            # pedidos simultáneos (ambos leen la fila N y calculan N+1) y con cero ventas no hay fila que
            # bloquear. La empresa siempre existe. El bloqueo dura hasta el final de la transacción de
            # quien guarda (mostrador y pedido público guardan dentro de su transacción), así el INSERT
            # ocurre antes de que otro pedido lea el último número.
            Empresa.objects.select_for_update().get(pk=self.empresa_id)
            # Ordenar por numero_factura es más confiable que por fecha
            ultima = (
                Venta.objects.filter(empresa=self.empresa)
                .select_for_update()
                .exclude(numero_factura='')
                .order_by('-id')  # id es siempre único y creciente
                .first()
            )
            if ultima and ultima.numero_factura:
                try:
                    ultimo_num = int(ultima.numero_factura.split('-')[-1])
                except ValueError:
                    ultimo_num = 0
            else:
                ultimo_num = 0
            return f"FAC-{str(ultimo_num + 1).zfill(6)}"
    
    def calcular_total(self):
        """Única fuente del cálculo de la factura (los precios de producto no incluyen IVA).

        subtotal = suma de los precios de los detalles
        base     = subtotal - descuento (nunca menor que 0)
        iva      = base * porcentaje_iva / 100
        total    = base + iva + envío + otros gastos (estos dos sin IVA, ver L8)

        El porcentaje queda guardado en la venta la primera vez; después no se
        vuelve a leer la configuración, así editar una factura vieja no la recalcula.
        """
        resultado = self.detalles.aggregate(suma_total=models.Sum('precio_unitario'))
        subtotal = redondear_dinero(resultado['suma_total'] or 0)

        if self.porcentaje_iva is None:
            config = ConfiguracionFactura.obtener_configuracion(self.empresa_id)
            self.porcentaje_iva = Decimal(str(config.porcentaje_iva or '0'))

        base_imponible = max(subtotal - self.descuento, Decimal('0'))
        iva = redondear_dinero(base_imponible * self.porcentaje_iva / Decimal('100'))
        # El envío y los otros gastos se suman sin IVA (confirmado por el dueño, ver L8).
        total = redondear_dinero(base_imponible + iva + self.envio + self.otros_gastos)

        # Si no cabe en DecimalField(10, 2) no se guarda nada; quien llama revierte su transacción.
        if max(subtotal, iva, total) > MONTO_MAXIMO:
            raise ValidationError(MENSAJE_TOTAL_MAXIMO)

        self.subtotal = subtotal
        self.iva = iva
        self.total = total

        self.save(update_fields=[
            'subtotal', 'iva', 'total', 'porcentaje_iva',
            'descuento', 'envio', 'otros_gastos', 'actualizado_en',
        ])

    def cantidad_productos(self):
        """Cuenta la cantidad de productos en la venta"""
        return self.detalles.count()


class DetalleVenta(models.Model):
    """Detalle de productos en cada venta"""
    objects = DetalleVentaQuerySet.as_manager()

    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='detalles', verbose_name="Venta")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, verbose_name="Producto")
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Precio")
    
    class Meta:
        verbose_name = "Detalle de Venta"
        verbose_name_plural = "Detalles de Venta"
    
    def delete(self, *args, **kwargs):
        # Lote 3c (S5): el detalle de una factura no se borra (salvo la sincronización de Sheets).
        if self.venta.origen != 'sheets':
            raise ValidationError(Venta.MENSAJE_SIN_BORRADO)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.producto.tipo_producto} - ${self.precio_unitario}"


def ruta_comprobante(instancia, nombre_original):
    """Nombre aleatorio para el archivo del comprobante (S6): nunca se usa el nombre que mandó el cliente.

    Solo se conserva la extensión si es de un formato de imagen permitido; el formulario ya la fija
    según el formato que Pillow verificó.
    """
    extension = os.path.splitext(nombre_original)[1].lower()
    if extension not in EXTENSIONES_COMPROBANTE:
        extension = ''
    return f'comprobantes/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{extension}'


class ComprobantePago(models.Model):
    """Foto de la transferencia que sube el cliente para pagar un pedido (Sprint 1, S5 y S6).

    Se llega a ella solo desde su pedido (por el token de la `Venta`); no hay rutas públicas por id.
    El dueño la revisa en T5: `revisado_por` y `revisado_en` quedan vacíos hasta entonces.
    """
    ESTADO_CHOICES = [
        ('pendiente', 'En revisión'),
        ('aprobado', 'Aprobado'),
        ('rechazado', 'Rechazado'),
    ]

    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='comprobantes', verbose_name='Pedido')
    imagen = models.ImageField(upload_to=ruta_comprobante, verbose_name='Imagen del comprobante')
    monto_declarado = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))],
        verbose_name='Monto declarado',
    )
    estado = models.CharField(max_length=10, choices=ESTADO_CHOICES, default='pendiente', verbose_name='Estado')
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='comprobantes_revisados', verbose_name='Revisado por',
    )
    revisado_en = models.DateTimeField(null=True, blank=True, verbose_name='Revisado en')
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name='Subido en')

    class Meta:
        verbose_name = 'Comprobante de pago'
        verbose_name_plural = 'Comprobantes de pago'
        ordering = ['-creado_en', '-id']

    def __str__(self):
        return f'Comprobante {self.get_estado_display()} de {self.venta.numero_factura} (${self.monto_declarado})'

    @property
    def monto_no_coincide(self):
        """True si el monto que declaró el cliente no es el total del pedido (T1b). Solo avisa: no cambia el estado."""
        return redondear_dinero(self.monto_declarado) != redondear_dinero(self.venta.total)


MAX_TEXTO_RECLAMO = 1000


class ReclamoPedido(models.Model):
    """Reclamo simple del cliente sobre un pedido entregado o cancelado (T1d, S3).

    Se crea solo desde la página del pedido (token UUID). Un pedido tiene a lo sumo un reclamo abierto
    (`atendido=False`); cuando el dueño lo marca atendido el cliente puede enviar otro.
    """
    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='reclamos', verbose_name='Pedido')
    texto = models.TextField(max_length=MAX_TEXTO_RECLAMO, verbose_name='Reclamo')
    atendido = models.BooleanField(default=False, verbose_name='Atendido')
    atendido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='reclamos_atendidos', verbose_name='Atendido por',
    )
    atendido_en = models.DateTimeField(null=True, blank=True, verbose_name='Atendido en')
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name='Enviado en')

    class Meta:
        verbose_name = 'Reclamo de pedido'
        verbose_name_plural = 'Reclamos de pedidos'
        ordering = ['-creado_en', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['venta'], condition=models.Q(atendido=False), name='reclamo_abierto_unico_por_pedido',
            ),
        ]

    def __str__(self):
        return f'Reclamo {"atendido" if self.atendido else "abierto"} de {self.venta.numero_factura}'


class ConfiguracionFactura(models.Model):
    """Configuración personalizable para facturas"""
    empresa = models.OneToOneField(Empresa, on_delete=models.CASCADE, related_name='configuracion_factura')
    nombre_empresa = models.CharField(max_length=200, default="Tiendita", verbose_name="Nombre de la empresa")
    nombre_personalizado = models.BooleanField(default=False, verbose_name="Nombre personalizado manualmente")
    ruc_empresa = models.CharField(max_length=20, blank=True, verbose_name="RUC de la empresa")
    direccion_empresa = models.TextField(blank=True, verbose_name="Dirección")
    telefono_empresa = models.CharField(max_length=50, blank=True, verbose_name="Teléfono")
    email_empresa = models.EmailField(blank=True, verbose_name="Email")
    
    # Configuración de Impuestos y Cliente por defecto
    porcentaje_iva = models.DecimalField(
        max_digits=5, decimal_places=2, default=15.00, verbose_name="Porcentaje de IVA",
        validators=[
            MinValueValidator(0, message="El porcentaje de IVA no puede ser negativo."),
            MaxValueValidator(30, message="El porcentaje de IVA no puede ser mayor a 30."),
        ],
    )
    texto_consumidor_final = models.CharField(max_length=100, default="CONSUMIDOR FINAL", verbose_name="Texto Consumidor Final")
    id_consumidor_final = models.CharField(max_length=20, default=CONSUMIDOR_FINAL_SRI, verbose_name="ID Consumidor Final")
    
    # Información adicional
    mensaje_factura = models.TextField(blank=True, verbose_name="Mensaje en factura", 
                                       help_text="Mensaje que aparece al pie de la factura")
    mensaje_deuda = models.TextField(blank=True, verbose_name="Mensaje para deudas", 
                                       help_text="Mensaje predeterminado al compartir comprobantes de deuda por WhatsApp")
    
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Configuración de Factura"
        verbose_name_plural = "Configuración de Facturas"
    
    def __str__(self):
        return f"Configuración de {self.nombre_empresa}"
    
    @classmethod
    def obtener_configuracion(cls, empresa_id):
        """Obtiene o crea la configuración para la empresa"""
        config, created = cls.objects.get_or_create(empresa_id=empresa_id)
        
        # Sincronizar automáticamente si NO ha sido personalizado y es distinto al de la BD principal
        if not config.nombre_personalizado:
            # OPTIMIZACIÓN 3: Consultar solo el nombre de la empresa para evitar un objeto completo
            empresa_nombre = Empresa.objects.filter(id=empresa_id).values_list('nombre', flat=True).first()
            if empresa_nombre and config.nombre_empresa != empresa_nombre:
                config.nombre_empresa = empresa_nombre
                config.save(update_fields=['nombre_empresa', 'actualizado_en'])
            
        return config


class RegistroAuditoria(models.Model):
    """Lote 3c (S4): quién hizo qué y cuándo en las operaciones críticas de facturación.

    Se escribe con `ventas.auditoria.auditar`, dentro de la misma transacción que la operación:
    si la operación se revierte, el registro también. Solo datos de negocio, nunca secretos.
    """
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name='registros_auditoria')
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='registros_auditoria')
    accion = models.CharField(max_length=50, db_index=True)
    modelo = models.CharField(max_length=50)
    objeto_id = models.PositiveIntegerField(null=True, blank=True)
    descripcion = models.CharField(max_length=255)
    datos = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Registro de auditoría"
        verbose_name_plural = "Registros de auditoría"
        ordering = ['-creado', '-id']

    def __str__(self):
        return f"{self.creado:%d/%m/%Y %H:%M} {self.accion} {self.modelo} #{self.objeto_id}"
