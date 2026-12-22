import calendar
import re
import math
import os
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.contrib.auth.models import User

from .fields import EncryptedTextField
from .validators import validar_color_hex



# Color de marca de quien no eligió uno (rediseño 5.x): índigo, contraste 7.9:1 con texto blanco.
COLOR_MARCA_POR_DEFECTO = "#4338CA"

class Plan(models.Model):
    """
    Planes de suscripción SaaS y los módulos que incluyen.
    """
    nombre = models.CharField(max_length=50, verbose_name="Nombre del Plan")
    descripcion = models.TextField(blank=True)
    precio_mensual = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    precio_anual = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    # Usamos string 'usuarios.ModuloSaaS' para evitar importación circular
    modulos = models.ManyToManyField('usuarios.ModuloSaaS', blank=True, related_name="planes")

    # Límite de empleados que una empresa puede crear bajo este plan.
    # Deja en null/blank para no aplicar límite (empleados ilimitados).
    limite_empleados = models.PositiveIntegerField(
        null=True, blank=True,
        verbose_name="Límite de empleados",
        help_text="Deja vacío para permitir empleados ilimitados en este plan."
    )

    class Meta:
        verbose_name = "Plan"
        verbose_name_plural = "Planes"

    def __str__(self):
        return self.nombre


class Empresa(models.Model):
    nombre = models.CharField(max_length=200)
    slug = models.SlugField(max_length=200, unique=True, help_text="URL amigable para la empresa (ej: mi-tienda)")
    activa = models.BooleanField(default=True)
    suspension_manual = models.BooleanField(
        default=False,
        verbose_name="Suspensión administrativa",
        help_text="Indica que la empresa fue suspendida manualmente por un administrador."
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    # --- PERSONALIZACIÓN DE LA EMPRESA ---
    # Contacto y Redes
    telefono_whatsapp = models.CharField(max_length=20, blank=True, help_text="Incluir código de país, ej: 593991234567")
    instagram_url = models.URLField(blank=True, verbose_name="URL de Instagram")
    facebook_url = models.URLField(blank=True, verbose_name="URL de Facebook")
    youtube_url = models.URLField(blank=True, verbose_name="URL de YouTube")
    sitio_web = models.URLField(blank=True, verbose_name="Sitio Web")
    tiktok_url = models.URLField(blank=True, verbose_name="URL de TikTok")
    x_url = models.URLField(blank=True, verbose_name="URL de X (Twitter)")

    # Landing Page del Cliente Final (Catálogo)
    landing_titulo = models.CharField(max_length=200, blank=True, default="Bienvenido a nuestra tienda")
    landing_descripcion = models.TextField(blank=True, default="Descubre nuestros mejores productos al mejor precio.")
    mensaje_promocional = models.CharField(max_length=150, blank=True, help_text="Banner superior. Ej: ¡Envío gratis en compras mayores a $50!")
    color_primario = models.CharField(max_length=7, default=COLOR_MARCA_POR_DEFECTO, validators=[validar_color_hex], help_text="Color de tu marca en hexadecimal (Ej: #4338CA). Si no eliges uno, se usa el índigo de DanStore.")
    color_fondo = models.CharField(max_length=7, default="#faf9f7", validators=[validar_color_hex], help_text="Color de fondo de la tienda")
    color_cabecera = models.CharField(max_length=7, default="#faf9f7", validators=[validar_color_hex], help_text="Color de la barra de navegación")
    color_texto = models.CharField(max_length=7, default="#1a1611", validators=[validar_color_hex], help_text="Color principal de los textos")

    # Panel del día (Sprint 2, S4): cada negocio decide desde cuántas unidades un producto "se está agotando".
    # null=True solo en la base: Django 4.2 no pone el default en la columna y las pruebas de
    # migración insertan empresas con modelos históricos sin este campo. Vacío = 2 (estadisticas.umbral_stock_bajo).
    umbral_stock_bajo = models.PositiveSmallIntegerField(
        default=2, null=True, validators=[MinValueValidator(1), MaxValueValidator(1000)],
        verbose_name="Umbral de poco stock",
        help_text="Un producto con estas unidades o menos aparece en «Stock por agotarse» del Dashboard. Entre 1 y 1000.",
    )

    logo = models.ImageField(upload_to='empresas/logos/', null=True, blank=True, verbose_name="Logotipo de la Tienda")
    hero_image = models.ImageField(upload_to='empresas/hero/', null=True, blank=True, verbose_name="Imagen de Portada (Hero)")

    # Plantillas de Mensajes del Sistema
    mensaje_planes = models.TextField(blank=True, default="Hola, soy de la empresa {empresa}. Me interesa renovar/adquirir el plan {plan}.")
    # -------------------------------------

    # --- INTEGRACIÓN GOOGLE SHEETS ---
    # Antes se guardaba como archivo JSON en texto plano en MEDIA_ROOT
    # (se perdía en cada deploy de Render por el filesystem efímero, y
    # cualquiera con acceso al servidor podía leer el refresh_token).
    # Ahora se guarda cifrado (Fernet) directamente en la base de datos.
    google_oauth_credentials = EncryptedTextField(
        blank=True,
        verbose_name="Credenciales OAuth de Google Sheets",
        help_text="JSON con token/refresh_token de Google, cifrado en reposo. No editar manualmente."
    )
    google_sheets_config = models.JSONField(
        default=dict,
        blank=True,
        verbose_name="Configuración de sincronización con Google Sheets",
        help_text="URL de la hoja, rango de celdas y última sincronización. No contiene datos sensibles."
    )
    # -----------------------------------

    class Meta:
        verbose_name = 'Empresa'
        verbose_name_plural = 'Empresas'

    def __str__(self):
        return self.nombre

    @property
    def acceso_activo(self):
        # Sin suscripción se trata como suspendida (S7): no hay acceso gratis.
        suscripcion = getattr(self, 'suscripcion', None)
        return self.activa and suscripcion is not None and not suscripcion.esta_vencida


class SuscripcionEmpresa(models.Model):
    """Gestión de la suscripción SaaS activa para la empresa"""
    TIPO_PLAN_CHOICES = [
        ('mensual', 'Mensual'),
        ('anual', 'Anual'),
    ]

    empresa = models.OneToOneField(Empresa, on_delete=models.CASCADE, related_name='suscripcion')
    plan = models.ForeignKey(Plan, on_delete=models.RESTRICT, related_name='suscripciones', null=True, blank=True)
    tipo_plan = models.CharField(max_length=20, choices=TIPO_PLAN_CHOICES, default='mensual')
    fecha_inicio = models.DateTimeField(default=timezone.now)
    fecha_vencimiento = models.DateTimeField()
    # Lote 3b (S2): cancelar = no renovar. Conserva el acceso hasta fecha_vencimiento.
    cancelada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                      editable=False, related_name='suscripciones_canceladas')

    MENSAJE_ANUAL_A_MENSUAL = "Este plan se definió como anual y no puede cambiarse a mensual."
    MENSAJE_CANCELADA = ("Esta suscripción fue cancelada: no se renueva y sigue activa hasta su vencimiento. "
                         "Para volver a contratar, contacta a soporte.")

    # Desde cuántos días antes del vencimiento se puede renovar (S3).
    VENTANA_RENOVACION_DIAS = 7

    @staticmethod
    def sumar_periodo(fecha_base, tipo_plan):
        """Fecha que resulta de sumar un mes (o un año si es anual) a fecha_base."""
        meses_a_sumar = 12 if tipo_plan == 'anual' else 1
        mes = fecha_base.month - 1 + meses_a_sumar
        año = fecha_base.year + mes // 12
        mes = mes % 12 + 1
        dia = min(fecha_base.day, calendar.monthrange(año, mes)[1])
        return fecha_base.replace(year=año, month=mes, day=dia)

    def iniciar_periodo(self, ahora=None):
        """Fechas de una suscripción nueva según tipo_plan (S6). No guarda."""
        ahora = ahora or timezone.now()
        self.fecha_inicio = ahora
        self.fecha_vencimiento = self.sumar_periodo(ahora, self.tipo_plan)

    def _error_cambio_de_tipo(self):
        """S1: una suscripción anual vigente no pasa a mensual a mitad de periodo (renovar sí puede)."""
        if not self.pk or self.tipo_plan != 'mensual' or getattr(self, '_renovando', False):
            return None
        guardada = SuscripcionEmpresa.objects.filter(pk=self.pk).values('tipo_plan', 'fecha_vencimiento').first()
        if guardada and guardada['tipo_plan'] == 'anual' and guardada['fecha_vencimiento'] > timezone.now():
            return self.MENSAJE_ANUAL_A_MENSUAL
        return None

    def clean(self):
        super().clean()
        error = self._error_cambio_de_tipo()
        if error:
            raise ValidationError({'tipo_plan': error})

    def save(self, *args, **kwargs):
        # La regla vive en el modelo: el admin, el CRUD genérico y cualquier código nuevo la respetan.
        error = self._error_cambio_de_tipo()
        if error:
            raise ValidationError({'tipo_plan': error})
        super().save(*args, **kwargs)

    @property
    def esta_cancelada(self):
        return self.cancelada_en is not None

    def cancelar(self, usuario=None):
        """Cancela (no renovar). Devuelve False si ya estaba cancelada; no toca las fechas."""
        if self.esta_cancelada:
            return False
        self.cancelada_en = timezone.now()
        self.cancelada_por = usuario
        super().save(update_fields=['cancelada_en', 'cancelada_por'])
        return True

    def error_tipo_para(self, tipo_plan, ahora=None):
        """Mensaje si cobrar o renovar con `tipo_plan` pasaría una anual vigente a mensual (S1), o None.

        Lo usan `renovar()` y las pantallas de pago ANTES de cobrar, para no cobrar algo que no se aplica.
        """
        ahora = ahora or timezone.now()
        if tipo_plan == 'mensual' and self.tipo_plan == 'anual' and self.fecha_vencimiento > ahora:
            return self.MENSAJE_ANUAL_A_MENSUAL
        return None

    def renovar(self, plan=None, tipo_plan=None, ahora=None):
        if self.esta_cancelada:
            raise ValidationError(self.MENSAJE_CANCELADA)
        ahora = ahora or timezone.now()
        tipo_plan = tipo_plan or self.tipo_plan
        error = self.error_tipo_para(tipo_plan, ahora)
        if error:
            raise ValidationError({'tipo_plan': error})
        estaba_vencida = self.fecha_vencimiento <= ahora
        fecha_base = ahora if estaba_vencida else self.fecha_vencimiento

        self.plan = plan or self.plan
        self.tipo_plan = tipo_plan
        self.fecha_inicio = ahora if estaba_vencida else self.fecha_inicio
        self.fecha_vencimiento = self.sumar_periodo(fecha_base, tipo_plan)
        # Renovar no es un cambio a mitad de periodo: el periodo nuevo empieza al vencer el actual.
        self._renovando = True
        try:
            self.save(update_fields=[
                'plan', 'tipo_plan', 'fecha_inicio', 'fecha_vencimiento'
            ])
        finally:
            self._renovando = False
        return estaba_vencida

    def dias_restantes(self):
        delta = self.fecha_vencimiento - timezone.now()
        if delta.total_seconds() <= 0:
            return 0
        return math.ceil(delta.total_seconds() / 86400)

    @property
    def esta_vencida(self):
        """Regla única de bloqueo: vence exactamente en `fecha_vencimiento` (S4)."""
        return self.fecha_vencimiento <= timezone.now()

    @property
    def puede_renovarse(self):
        """Regla única de renovación (S3): vencida o a 7 días o menos de vencer.

        La usan el modelo, la vista del panel SaaS, el admin de Django y las plantillas.
        """
        if self.esta_cancelada:
            return False
        ventana = timedelta(days=self.VENTANA_RENOVACION_DIAS)
        return self.fecha_vencimiento - timezone.now() <= ventana

    def mensaje_fuera_de_ventana(self):
        if self.esta_cancelada:
            return self.MENSAJE_CANCELADA
        return (
            f"La suscripción de {self.empresa.nombre} todavía no puede renovarse: "
            f"solo se puede renovar desde {self.VENTANA_RENOVACION_DIAS} días antes del vencimiento "
            f"(faltan {self.dias_restantes()} días)."
        )

    def porcentaje_consumido(self):
        ahora = timezone.now()
        if ahora >= self.fecha_vencimiento:
            return 100

        # Con segundos (no días enteros) para que la última hora no marque 96-98 %.
        total_segundos = (self.fecha_vencimiento - self.fecha_inicio).total_seconds()
        if total_segundos <= 0:
            return 100

        consumidos = (ahora - self.fecha_inicio).total_seconds()
        porcentaje = (consumidos / total_segundos) * 100
        # int() trunca: solo se llega a 100 al vencer (ya cubierto arriba).
        return min(100, max(0, int(porcentaje)))

    def estado_color(self):
        pct = self.porcentaje_consumido()
        if pct < 75:
            return 'success'  # Verde
        elif pct < 90:
            return 'warning'  # Naranja
        return 'danger'       # Rojo

    def __str__(self):
        nombre_plan = self.plan.nombre if self.plan else "Sin Plan"
        return f"Suscripción {nombre_plan} ({self.get_tipo_plan_display()}) - {self.empresa.nombre}"


class InmutableAlCerrarse:
    """Lote 3b (S3): un pago confirmado o un comprobante revisado ya no cambia ni se borra.

    Cada modelo define ESTADOS_CERRADOS y CAMPOS_INMUTABLES. Pasar de `pendiente` al estado final
    sigue permitido (el registro guardado todavía estaba abierto); después, cualquier cambio en un
    campo de negocio o el borrado lanzan ValidationError, venga del admin, del CRUD genérico o del código.
    """
    MENSAJE_INMUTABLE = "Este pago ya fue revisado y no se puede modificar ni eliminar."

    def _estado_guardado(self):
        if not self.pk:
            return None
        return type(self).objects.filter(pk=self.pk).values_list('estado', flat=True).first()

    def _campos_cambiados(self, update_fields=None):
        """Campos de negocio cuyo valor en memoria difiere del guardado (compara valores, no texto)."""
        campos = [self._meta.get_field(c) for c in self.CAMPOS_INMUTABLES]
        if update_fields is not None:
            nombres = set(update_fields)
            campos = [c for c in campos if c.name in nombres or c.attname in nombres]
        guardado = type(self).objects.filter(pk=self.pk).values(*[c.attname for c in campos]).first() or {}
        cambiados = []
        for campo in campos:
            nuevo, previo = getattr(self, campo.attname), guardado.get(campo.attname)
            if isinstance(campo, models.FileField):
                nuevo, previo = str(nuevo or ''), str(previo or '')
            else:
                nuevo, previo = campo.to_python(nuevo), campo.to_python(previo)
            if nuevo != previo and not (nuevo in (None, '') and previo in (None, '')):
                cambiados.append(campo.name)
        return cambiados

    def save(self, *args, **kwargs):
        if self._estado_guardado() in self.ESTADOS_CERRADOS and self._campos_cambiados(kwargs.get('update_fields')):
            raise ValidationError(self.MENSAJE_INMUTABLE)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self._estado_guardado() in self.ESTADOS_CERRADOS:
            raise ValidationError(self.MENSAJE_INMUTABLE)
        return super().delete(*args, **kwargs)


class PagoSuscripcion(InmutableAlCerrarse, models.Model):
    """Pago de una suscripción hecho con una pasarela (T8, S9).

    Nace `pendiente` al crear el checkout y pasa a `confirmado` solo cuando el servidor
    verifica el pago con la pasarela. `id_pago` es único por pasarela: un mismo pago
    nunca renueva dos veces.
    """
    PASARELA_CHOICES = [
        ('stripe', 'Stripe'),
        ('paypal', 'PayPal'),
        ('mercadopago', 'Mercado Pago'),
        ('razorpay', 'Razorpay'),
    ]
    ESTADO_CHOICES = [
        ('pendiente', 'Pendiente'),
        ('confirmado', 'Confirmado'),
    ]

    codigo = models.UUIDField(default=uuid.uuid4, unique=True, editable=False,
                              help_text="Referencia interna que se envía a la pasarela.")
    empresa = models.ForeignKey(Empresa, on_delete=models.RESTRICT, related_name='pagos_suscripcion')
    plan = models.ForeignKey(Plan, on_delete=models.RESTRICT, related_name='pagos_suscripcion')
    tipo_plan = models.CharField(max_length=20, choices=SuscripcionEmpresa.TIPO_PLAN_CHOICES)
    pasarela = models.CharField(max_length=20, choices=PASARELA_CHOICES)
    referencia = models.CharField(max_length=255, help_text="Id del checkout en la pasarela.")
    id_pago = models.CharField(max_length=255, null=True, blank=True,
                               help_text="Id del pago en la pasarela, una vez verificado.")
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    moneda = models.CharField(max_length=3, default='USD')
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='pendiente')
    creado = models.DateTimeField(auto_now_add=True)
    confirmado_en = models.DateTimeField(null=True, blank=True)

    ESTADOS_CERRADOS = ('confirmado',)
    CAMPOS_INMUTABLES = ('empresa', 'plan', 'tipo_plan', 'pasarela', 'referencia', 'id_pago', 'monto', 'moneda', 'estado', 'confirmado_en')

    class Meta:
        verbose_name = "Pago de suscripción"
        verbose_name_plural = "Pagos de suscripción"
        ordering = ['-creado']
        constraints = [
            models.UniqueConstraint(fields=['pasarela', 'referencia'],
                                    name='pago_suscripcion_referencia_unica'),
            models.UniqueConstraint(fields=['pasarela', 'id_pago'],
                                    condition=models.Q(id_pago__isnull=False),
                                    name='pago_suscripcion_id_pago_unico'),
        ]

    def __str__(self):
        return f"{self.get_pasarela_display()} {self.referencia} - {self.empresa.nombre} ({self.estado})"


class Ticket(models.Model):
    """Modelo para gestionar los tickets de soporte técnico del SaaS"""
    ESTADOS = [
        ('abierto', 'Abierto'),
        ('en_progreso', 'En Progreso'),
        ('resuelto', 'Resuelto'),
        ('cerrado', 'Cerrado'),
    ]

    CATEGORIAS = [
        ('suspension', 'Suspensión de Cuenta'),
        ('facturacion', 'Problema de Facturación'),
        ('tecnico', 'Problema Técnico'),
        ('otro', 'Otro'),
    ]

    PRIORIDADES = [
        ('baja', 'Baja'),
        ('media', 'Media'),
        ('alta', 'Alta'),
        ('critica', 'Crítica'),
    ]

    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name='tickets')
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='tickets_creados')
    asunto = models.CharField(max_length=200)
    categoria = models.CharField(max_length=20, choices=CATEGORIAS, default='otro')
    prioridad = models.CharField(max_length=15, choices=PRIORIDADES, default='media')
    estado = models.CharField(max_length=20, choices=ESTADOS, default='abierto')

    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Ticket de Soporte"
        verbose_name_plural = "Tickets de Soporte"
        ordering = ['-actualizado_en']

    def __str__(self):
        return f"Ticket #{self.id} - {self.asunto} ({self.empresa.nombre})"


class MensajeTicket(models.Model):
    """Historial de mensajes o chat dentro de un ticket de soporte"""
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='mensajes')
    remitente = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    mensaje = models.TextField()
    adjunto = models.FileField(upload_to='tickets/adjuntos/', null=True, blank=True)
    es_staff = models.BooleanField(default=False, help_text="Indica si el mensaje fue enviado por el equipo de soporte (SaaS)")
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['creado_en']

    def __str__(self):
        return f"Mensaje en Ticket #{self.ticket.id} por {self.remitente.username if self.remitente else 'Desconocido'}"

# Comprobante de pago de la suscripción (S11): tamaño máximo y tipos de archivo reales.
MAX_TAMANO_COMPROBANTE = 5 * 1024 * 1024  # 5 MB

# Extensión permitida -> tipo real que debe tener el archivo (no nos fiamos solo del nombre).
TIPO_POR_EXTENSION_COMPROBANTE = {
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
    '.pdf': 'application/pdf',
}
EXTENSION_POR_TIPO_COMPROBANTE = {
    'image/jpeg': '.jpg', 'image/png': '.png', 'image/gif': '.gif',
    'image/webp': '.webp', 'application/pdf': '.pdf',
}


def tipo_real_de_comprobante(cabecera):
    """Tipo del archivo según sus primeros bytes (12 bastan); None si no es imagen ni PDF."""
    if cabecera.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if cabecera.startswith(b'\x89PNG'):
        return 'image/png'
    if cabecera.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if cabecera.startswith(b'RIFF') and cabecera[8:12] == b'WEBP':
        return 'image/webp'
    if cabecera.startswith(b'%PDF-'):
        return 'application/pdf'
    return None


def ruta_comprobante(instance, filename):
    """Ruta estable por empresa: pagos/comprobantes/empresa-<id>/<uuid>.<ext del tipo real>.

    Un nombre propio (uuid) evita choques y adivinanzas; el nombre que subió el dueño
    queda en `nombre_original`.
    """
    extension = EXTENSION_POR_TIPO_COMPROBANTE.get(instance.tipo_contenido, '')
    return f'pagos/comprobantes/empresa-{instance.empresa_id}/{uuid.uuid4().hex}{extension}'


class ComprobantePagoSuscripcion(InmutableAlCerrarse, models.Model):
    """Comprobante que sube el dueño al pagar su suscripción por transferencia o tarjeta (S11).

    Las dos formas de pago se hacen fuera de DanStore (tarjeta: link de pago o datáfono) y el
    dueño sube el comprobante. Queda `pendiente` hasta que el superadmin lo aprueba (renueva la
    suscripción) o lo rechaza con un motivo; se revisa una sola vez. Los datos del archivo
    (nombre original, tipo, tamaño y SHA-256) quedan guardados para poder analizarlo después.
    """
    METODO_CHOICES = [
        ('transferencia', 'Transferencia bancaria'),
        ('tarjeta', 'Tarjeta'),
    ]
    ESTADO_CHOICES = [
        ('pendiente', 'Pendiente'),
        ('aprobado', 'Aprobado'),
        ('rechazado', 'Rechazado'),
    ]

    metodo = models.CharField(max_length=20, choices=METODO_CHOICES, default='transferencia')
    empresa = models.ForeignKey(Empresa, on_delete=models.RESTRICT, related_name='comprobantes_pago')
    plan = models.ForeignKey(Plan, on_delete=models.RESTRICT, related_name='comprobantes_pago')
    tipo_plan = models.CharField(max_length=20, choices=SuscripcionEmpresa.TIPO_PLAN_CHOICES)
    # Precio del plan al momento de reportar el pago: no cambia si el plan cambia después.
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    titular = models.CharField(max_length=150, verbose_name="Titular de la cuenta o tarjeta")
    cedula = models.CharField(max_length=20, verbose_name="Cédula o RUC")
    comprobante = models.FileField(upload_to=ruta_comprobante, max_length=255)
    # Datos del archivo, para leerlo después (p. ej. con IA) sin volver a abrirlo.
    nombre_original = models.CharField(max_length=255, blank=True)
    tipo_contenido = models.CharField(max_length=50, blank=True)
    tamano = models.PositiveIntegerField(default=0, help_text="Bytes.")
    sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='pendiente', db_index=True)
    motivo_rechazo = models.TextField(blank=True)
    ticket = models.ForeignKey(Ticket, on_delete=models.SET_NULL, null=True, blank=True, related_name='comprobantes_pago')
    creado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='comprobantes_pago_subidos')
    creado_en = models.DateTimeField(auto_now_add=True)
    revisado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='comprobantes_pago_revisados')
    revisado_en = models.DateTimeField(null=True, blank=True)

    ESTADOS_CERRADOS = ('aprobado', 'rechazado')
    CAMPOS_INMUTABLES = ('metodo', 'empresa', 'plan', 'tipo_plan', 'monto', 'titular', 'cedula', 'comprobante', 'estado', 'motivo_rechazo', 'revisado_por', 'revisado_en',
                         # evidencia del archivo (verificación independiente, D2)
                         'nombre_original', 'tipo_contenido', 'tamano', 'sha256', 'ticket', 'creado_por')

    class Meta:
        verbose_name = "Comprobante de pago de suscripción"
        verbose_name_plural = "Comprobantes de pago de suscripción"
        ordering = ['-creado_en']

    def __str__(self):
        return f"Comprobante #{self.pk} - {self.empresa.nombre} - {self.get_metodo_display()} ({self.get_estado_display()})"


class ConfiguracionSaaS(models.Model):
    """Configuración global del sistema SaaS (Pasarelas de pago, APIs)"""
    stripe_secret_key = EncryptedTextField(blank=True, verbose_name="Clave secreta de Stripe")
    paypal_client_id = models.CharField(max_length=255, blank=True, verbose_name="ID de cliente de PayPal")
    paypal_secret_key = EncryptedTextField(blank=True, verbose_name="Clave secreta de PayPal")
    payphone_token = EncryptedTextField(blank=True, verbose_name="Token de acceso de PayPhone")
    support_email = models.EmailField(blank=True, null=True, verbose_name="Email de Soporte", help_text="Correo para recibir y enviar notificaciones de tickets")
    nombre_plataforma = models.CharField(max_length=100, default="Tiendita SaaS", verbose_name="Nombre de la Plataforma")

    # --- AJUSTES GLOBALES (Settings) ---
    # Estos campos corresponden a la pestaña "Ajustes Globales" del panel
    # SaaS. Antes el formulario los enviaba por POST pero el modelo no los
    # tenía, así que se perdían en silencio al guardar (ver comentario que
    # existía en saas_configuracion antes de esta corrección).

    # Color de marca del panel de administración SaaS (no confundir con
    # Empresa.color_primario, que es el color de la TIENDA de cada tenant).
    theme_color = models.CharField(
        max_length=7,
        blank=True,
        default="#0d6efd",
        verbose_name="Color del Tema (SaaS)",
        help_text="Color Hexadecimal del panel de administración. Ej: #0d6efd"
    )

    # Seguridad: bloqueo temporal tras varios intentos fallidos de login.
    login_lockout_enabled = models.BooleanField(
        default=False,
        verbose_name="Bloqueo por intentos fallidos",
        help_text="Bloquea temporalmente una cuenta después de varios intentos de acceso incorrectos."
    )
    login_max_attempts = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(3)],
        verbose_name="Intentos máximos de login",
        help_text="Cantidad de intentos fallidos antes del bloqueo. Mínimo: 3."
    )
    login_lockout_minutes = models.PositiveIntegerField(
        default=15,
        validators=[MinValueValidator(1)],
        verbose_name="Duración del bloqueo (minutos)",
        help_text="Tiempo durante el que se bloquea el acceso después de alcanzar el límite."
    )

    # Política global de inactividad definida por el dueño del software.
    # Se aplica a todos los usuarios autenticados del sistema.
    session_timeout = models.PositiveIntegerField(
        default=1440,
        validators=[MinValueValidator(5)],
        verbose_name="Duración de sesión (minutos)",
        help_text="Minutos de inactividad antes de cerrar la sesión automáticamente. Valor mínimo: 5 minutos. Ej: 1440 = 24 horas."
    )
    # -----------------------------------

    SMTP_ENCRYPTION_CHOICES = [
        ('none', 'Sin cifrado'),
        ('starttls', 'STARTTLS'),
        ('ssl', 'SSL implícito'),
    ]

    smtp_host = models.CharField(max_length=255, blank=True, verbose_name="Servidor SMTP")
    smtp_port = models.PositiveIntegerField(default=587, verbose_name="Puerto SMTP")
    smtp_user = models.CharField(max_length=255, blank=True, verbose_name="Usuario SMTP")
    smtp_password = EncryptedTextField(blank=True, verbose_name="Contraseña SMTP")
    smtp_encryption = models.CharField(max_length=20, choices=SMTP_ENCRYPTION_CHOICES, default='starttls', verbose_name="Cifrado SMTP")
    smtp_from_name = models.CharField(max_length=120, blank=True, default='Tiendita SaaS', verbose_name="Nombre del remitente")
    smtp_from_email = models.EmailField(blank=True, default='', verbose_name="Correo remitente")
    smtp_test_mode = models.BooleanField(default=False, verbose_name="Modo prueba", help_text="Redirige los correos a una sola casilla mientras pruebas la integración")
    smtp_test_recipient = models.EmailField(blank=True, default='', verbose_name="Correo de prueba")
    smtp_last_test_status = models.CharField(max_length=20, blank=True, default='', verbose_name="Estado último test")
    smtp_last_test_message = models.TextField(blank=True, default='', verbose_name="Detalle último test")
    smtp_last_test_at = models.DateTimeField(null=True, blank=True, verbose_name="Último test SMTP")
    smtp_max_attachment_mb = models.PositiveIntegerField(default=25, verbose_name="Límite adjunto (MB)")
    smtp_daily_limit = models.PositiveIntegerField(default=500, verbose_name="Límite diario de correos")
    smtp_retry_attempts = models.PositiveIntegerField(default=3, verbose_name="Reintentos SMTP")
    smtp_retry_delay_seconds = models.PositiveIntegerField(default=2, verbose_name="Espera entre reintentos (s)")

    # --- REDES Y CONTACTO DEL SAAS ---
    telefono_whatsapp = models.CharField(max_length=20, blank=True, verbose_name="WhatsApp de Soporte", help_text="Incluir código de país, ej: 593991234567")
    instagram_url = models.URLField(blank=True, verbose_name="Instagram del SaaS")
    facebook_url = models.URLField(blank=True, verbose_name="Facebook del SaaS")
    sitio_web = models.URLField(blank=True, verbose_name="Sitio Web del SaaS")
    tiktok_url = models.URLField(blank=True, verbose_name="TikTok del SaaS")
    x_url = models.URLField(blank=True, verbose_name="X (Twitter) del SaaS")

    # --- TRANSFERENCIAS BANCARIAS LOCALES ---
    transferencia_active = models.BooleanField(default=False, verbose_name="Activar Pago por Transferencia")
    banco_pichincha = models.TextField(blank=True, help_text="Ej: Cta. Ahorros #123456789 - Juan Pérez - CI: 0999999999")
    banco_pichincha_2 = models.TextField(blank=True, verbose_name="Banco Pichincha (Cuenta 2)", help_text="Ej: Cta. Corriente #987654321 - Mi Empresa S.A.")
    banco_guayaquil = models.TextField(blank=True, help_text="Ej: Cta. Corriente #987654321 - Juan Pérez")
    banco_jep = models.TextField(blank=True, help_text="Ej: Cta. Ahorros #456123 - Juan Pérez")
    # -----------------------------------------

    # --- PASARELAS DE PAGO ADICIONALES ---

    # Stripe: le faltaba el toggle de activación y la clave pública
    # (publishable key), que NO es secreta y por eso no usa
    # EncryptedTextField — igual que paypal_client_id y razorpay_key_id.
    stripe_active = models.BooleanField(default=False, verbose_name="Activar Stripe")
    stripe_public_key = models.CharField(max_length=255, blank=True, verbose_name="Clave pública de Stripe")

    # PayPal: le faltaba el toggle de activación (ya tenía client_id y
    # secret_key).
    paypal_active = models.BooleanField(default=False, verbose_name="Activar PayPal")

    # PayPhone: le faltaba el toggle de activación (ya tenía el token).
    payphone_active = models.BooleanField(default=False, verbose_name="Activar PayPhone")

    mercadopago_active = models.BooleanField(default=False, verbose_name="Activar MercadoPago")
    mercadopago_token = EncryptedTextField(blank=True, verbose_name="Token de acceso de MercadoPago")

    coinbase_active = models.BooleanField(default=False, verbose_name="Activar Coinbase Commerce")
    coinbase_api_key = EncryptedTextField(blank=True, verbose_name="Clave de API de Coinbase")

    razorpay_active = models.BooleanField(default=False, verbose_name="Activar Razorpay")
    razorpay_key_id = models.CharField(max_length=255, blank=True, verbose_name="ID de clave de Razorpay")
    razorpay_key_secret = EncryptedTextField(blank=True, verbose_name="Clave secreta de Razorpay")
    # -----------------------------------------

    class Meta:
        verbose_name = "Configuración SaaS"
        verbose_name_plural = "Configuración SaaS"

    def __str__(self):
        return "Credenciales de Pago Globales"


class StorefrontConfig(models.Model):
    """
    Configuración individual y desacoplada de la tienda pública.
    Reemplaza los campos que antes ensuciaban el modelo Empresa.
    """
    empresa = models.OneToOneField('empresas.Empresa', on_delete=models.CASCADE, related_name='storefront_config')

    # Textos
    landing_titulo = models.CharField(max_length=150, blank=True)
    landing_descripcion = models.TextField(blank=True)
    mensaje_promocional = models.CharField(max_length=200, blank=True)

    # Recursos visuales
    logo = models.ImageField(upload_to='tienda/logos/', null=True, blank=True)
    hero_image = models.ImageField(upload_to='tienda/banners/', null=True, blank=True)
    color_primario = models.CharField(max_length=20, default='#0d6efd', validators=[validar_color_hex])

    # Layout Builder (Para guardar el orden arrastrable en formato JSON)
    layout_blocks = models.JSONField(default=list, blank=True, help_text="Configuración dinámica de bloques visuales")

    # Redes Sociales (Desacopladas)
    instagram_url = models.URLField(blank=True)
    facebook_url = models.URLField(blank=True)
    tiktok_url = models.URLField(blank=True)
    youtube_url = models.URLField(blank=True)
    x_url = models.URLField(blank=True)

    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Storefront de {self.empresa.nombre}"


class HorarioAtencion(models.Model):
    """
    Horario de atención de una empresa: una fila por día de la semana (S16).

    Las filas se crean al pedirlas (`semana`), no al crear la empresa: así las empresas que ya
    existen no necesitan una migración de datos. Valor inicial: los 7 días abiertos de 08:00 a
    18:00, editable por el dueño desde "Mi Perfil". Un horario no puede pasar la medianoche:
    el cierre es siempre posterior a la apertura del mismo día.

    Los métodos de clase `esta_abierto`, `resumen_semana` y `validar_entrega` son la API que usan
    el pedido (Venta.clean) y, más adelante, el agente de WhatsApp (S17). Solo leen: no crean filas.
    """
    DIAS = (
        (0, 'Lunes'),
        (1, 'Martes'),
        (2, 'Miércoles'),
        (3, 'Jueves'),
        (4, 'Viernes'),
        (5, 'Sábado'),
        (6, 'Domingo'),
    )
    # "El negocio está cerrado los ..." (plural en minúscula).
    DIAS_PLURAL = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábados', 'domingos')
    APERTURA_DEFECTO = time(8, 0)
    CIERRE_DEFECTO = time(18, 0)

    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='horarios')
    dia_semana = models.PositiveSmallIntegerField(choices=DIAS, verbose_name="Día")
    abierto = models.BooleanField(default=True, verbose_name="Abierto")
    apertura = models.TimeField(null=True, blank=True, verbose_name="Apertura")
    cierre = models.TimeField(null=True, blank=True, verbose_name="Cierre")

    class Meta:
        verbose_name = 'Horario de atención'
        verbose_name_plural = 'Horarios de atención'
        ordering = ['empresa_id', 'dia_semana']
        constraints = [
            models.UniqueConstraint(fields=['empresa', 'dia_semana'], name='horario_unico_por_empresa_dia'),
        ]

    def __str__(self):
        nombre = self.get_dia_semana_display()
        if not self.abierto:
            return f"{nombre}: cerrado"
        return f"{nombre}: {self._hora(self.apertura)} - {self._hora(self.cierre)}"

    @staticmethod
    def _hora(valor):
        return valor.strftime('%H:%M') if valor else None

    def clean(self):
        super().clean()
        if not self.abierto:
            return  # Cerrado: las horas pueden quedar vacías y no se validan.
        errores = {}
        if self.apertura is None:
            errores['apertura'] = 'Indica la hora de apertura.'
        if self.cierre is None:
            errores['cierre'] = 'Indica la hora de cierre.'
        if not errores and self.cierre <= self.apertura:
            errores['cierre'] = 'La hora de cierre debe ser posterior a la de apertura.'
        if errores:
            raise ValidationError(errores)

    # --- Lectura de la semana ---

    @classmethod
    def _por_defecto(cls, empresa, dia):
        return cls(empresa=empresa, dia_semana=dia, abierto=True,
                   apertura=cls.APERTURA_DEFECTO, cierre=cls.CIERRE_DEFECTO)

    @classmethod
    def semana(cls, empresa, crear=True):
        """Los 7 días de la empresa, de lunes a domingo, siempre de esa empresa.

        Con `crear=True` (para editar) guarda los días que falten con el valor inicial; no pisa
        los ya guardados. Con `crear=False` (para consultar) no escribe nada: los días que falten
        se devuelven como instancias sin guardar con el valor inicial.
        """
        guardados = {h.dia_semana: h for h in cls.objects.filter(empresa=empresa)}
        faltan = [d for d in range(7) if d not in guardados]
        if faltan and crear:
            # ignore_conflicts: dos peticiones a la vez no chocan con la restricción única.
            cls.objects.bulk_create(
                [cls._por_defecto(empresa, d) for d in faltan], ignore_conflicts=True)
            guardados = {h.dia_semana: h for h in cls.objects.filter(empresa=empresa)}
            faltan = [d for d in range(7) if d not in guardados]
        return [guardados.get(d) or cls._por_defecto(empresa, d) for d in range(7)]

    @classmethod
    def _a_hora_local(cls, fecha_hora):
        """Datetime con zona -> hora local de la zona del proyecto; ingenuo -> ya es local."""
        if not isinstance(fecha_hora, datetime):
            raise TypeError("fecha_hora debe ser un datetime.")
        if timezone.is_aware(fecha_hora):
            return timezone.localtime(fecha_hora)
        return fecha_hora

    @classmethod
    def _horario_de(cls, empresa, fecha_hora):
        local = cls._a_hora_local(fecha_hora)
        return cls.semana(empresa, crear=False)[local.weekday()], local.time()

    @classmethod
    def esta_abierto(cls, empresa, fecha_hora):
        """True si la empresa atiende en ese momento (apertura <= hora < cierre, día abierto).

        La hora exacta de cierre ya cuenta como cerrado. Un datetime con zona se convierte a la
        hora local (America/Guayaquil); uno ingenuo se toma como hora local.
        """
        horario, hora = cls._horario_de(empresa, fecha_hora)
        return bool(horario.abierto and horario.apertura <= hora < horario.cierre)

    @classmethod
    def resumen_semana(cls, empresa):
        """Semana lista para serializar (JSON): una fila por día, de lunes a domingo.

        {'dia': 0-6, 'nombre': 'Lunes', 'abierto': bool, 'apertura': 'HH:MM' | None,
        'cierre': 'HH:MM' | None}. Un día cerrado va con apertura y cierre en None.
        """
        resumen = []
        for h in cls.semana(empresa, crear=False):
            resumen.append({
                'dia': h.dia_semana,
                'nombre': h.get_dia_semana_display(),
                'abierto': h.abierto,
                'apertura': cls._hora(h.apertura) if h.abierto else None,
                'cierre': cls._hora(h.cierre) if h.abierto else None,
            })
        return resumen

    @classmethod
    def validar_entrega(cls, empresa, fecha_hora):
        """Mensaje de error en español si la empresa no atiende en `fecha_hora`; None si sí.

        Solo mira el horario de atención (no si la fecha ya pasó). Pensado para Venta.clean().
        """
        horario, hora = cls._horario_de(empresa, fecha_hora)
        if not horario.abierto:
            return f"El negocio está cerrado los {cls.DIAS_PLURAL[horario.dia_semana]}."
        if not (horario.apertura <= hora < horario.cierre):
            return f"Elige una hora entre {cls._hora(horario.apertura)} y {cls._hora(horario.cierre)}."
        return None


def validar_numero_cuenta(valor):
    """Número de cuenta: solo dígitos, entre 6 y 20 (los bancos de Ecuador usan de 7 a 12)."""
    if not valor.isascii() or not valor.isdigit():
        raise ValidationError('El número de cuenta solo puede tener dígitos.', code='numero_no_digitos')
    if not 6 <= len(valor) <= 20:
        raise ValidationError('El número de cuenta debe tener entre 6 y 20 dígitos.', code='numero_largo')


class CuentaBancaria(models.Model):
    """
    Cuenta bancaria de un negocio, donde sus clientes hacen la transferencia (S5).

    Es la cuenta de cada empresa, distinta de la de `ConfiguracionSaaS`, que es la de la
    plataforma. La empresa siempre sale de la sesión del dueño, nunca de un formulario (S9).
    Las cuentas inactivas se conservan pero no se muestran al cliente: usar `activas_de`.
    """
    TIPOS = (
        ('ahorros', 'Ahorros'),
        ('corriente', 'Corriente'),
    )

    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='cuentas_bancarias')
    banco = models.CharField(max_length=100, verbose_name="Banco")
    tipo = models.CharField(max_length=10, choices=TIPOS, default='ahorros', verbose_name="Tipo de cuenta")
    # max_length 30 (no 20): el límite real de 6 a 20 dígitos lo da el validador, con su mensaje en español.
    numero = models.CharField(max_length=30, validators=[validar_numero_cuenta], verbose_name="Número de cuenta")
    titular = models.CharField(max_length=150, verbose_name="Titular")
    activa = models.BooleanField(default=True, verbose_name="Activa")

    class Meta:
        verbose_name = 'Cuenta bancaria'
        verbose_name_plural = 'Cuentas bancarias'
        ordering = ['banco', 'id']

    def __str__(self):
        return f"{self.banco} {self.get_tipo_display()} {self.numero} ({self.empresa})"

    @classmethod
    def activas_de(cls, empresa):
        """Queryset de las cuentas activas de `empresa` (y solo de ella), para la página del pedido."""
        return cls.objects.filter(empresa=empresa, activa=True)


DOMINIO_VALIDO = re.compile(r'^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')


def validar_dominio(valor):
    """Nombre de dominio sin protocolo ni ruta, por ejemplo tienda.ejemplo.com (Tienda T7, S11)."""
    if valor and not DOMINIO_VALIDO.match(valor.strip().lower()):
        raise ValidationError('Escribe solo el dominio, por ejemplo tienda.ejemplo.com (sin http:// ni espacios).')


class AjustesTienda(models.Model):
    """Ajustes de la tienda online que no son de diseño (tienda T3, S6). Uno por empresa.

    Solo se editan dentro del módulo Tienda online. `StorefrontConfig` queda sin uso (pendiente de quitar).
    """
    empresa = models.OneToOneField('empresas.Empresa', on_delete=models.CASCADE, related_name='ajustes_tienda')
    retiro_activo = models.BooleanField('Retiro en el local', default=True)
    domicilio_activo = models.BooleanField('Envío a domicilio', default=True)
    exige_cuenta = models.BooleanField('Pedir cuenta para comprar', default=False)  # T3: invitado primero

    # Tienda T7 (S10): diseño propio de cada tienda, con temas base y variantes (sin duplicar plantillas).
    TEMA_CHOICES = [('clasico', 'Clásico'), ('moderno', 'Moderno'), ('minimal', 'Minimal'), ('calido', 'Cálido')]
    TIPOGRAFIA_CHOICES = [('elegante', 'Elegante (con serifa)'), ('moderna', 'Moderna'), ('redondeada', 'Redondeada')]
    TARJETAS_CHOICES = [('grande', 'Fotos grandes'), ('compacta', 'Compactas'), ('lista', 'En lista')]
    PORTADA_CHOICES = [('simple', 'Título y descripción'), ('banner', 'Banner con imagen')]
    tema = models.CharField('Tema', max_length=12, choices=TEMA_CHOICES, default='clasico')
    tipografia = models.CharField('Tipografía', max_length=12, choices=TIPOGRAFIA_CHOICES, default='elegante')
    tarjetas = models.CharField('Tarjetas de producto', max_length=12, choices=TARJETAS_CHOICES, default='grande')
    portada = models.CharField('Portada', max_length=12, choices=PORTADA_CHOICES, default='simple')
    animaciones = models.BooleanField('Animaciones suaves', default=True,
                                      help_text='Siempre se desactivan si el cliente pidió reducir movimiento.')
    # Tienda T7 (S11): preparado para el futuro; hoy NO se usa para enrutar (la tienda vive en /tienda/<slug>/).
    dominio_personalizado = models.CharField(
        'Dominio propio (todavía no activo)', max_length=253, null=True, blank=True, unique=True,
        validators=[validar_dominio], error_messages={'unique': 'Ese dominio ya lo usa otra tienda.'})
    # Pulido T1 (S1): el paso «Horario» de la guía solo cuenta cuando el dueño GUARDA los horarios;
    # abrir la pantalla crea las 7 filas con el valor inicial pero no confirma nada.
    horario_confirmado_en = models.DateTimeField('Horario confirmado', null=True, blank=True)

    # Compra robusta T1e (S1): QR de pago gratuito del negocio (Deuna, banco); la imagen la sube el dueño.
    qr_pago = models.ImageField('QR de pago', upload_to='tienda/qr/', null=True, blank=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    MENSAJE_SIN_ENTREGA = 'Deja activo al menos el retiro en el local o el envío a domicilio.'

    class Meta:
        verbose_name = 'ajustes de la tienda'
        verbose_name_plural = 'ajustes de las tiendas'

    def __str__(self):
        return f'Ajustes de la tienda de {self.empresa}'

    def clean(self):
        super().clean()
        if not (self.retiro_activo or self.domicilio_activo):
            raise ValidationError(self.MENSAJE_SIN_ENTREGA)

    def save(self, *args, **kwargs):
        self.dominio_personalizado = (self.dominio_personalizado or '').strip().lower() or None
        super().save(*args, **kwargs)

    def confirmar_horario(self):
        """Marca que el dueño guardó sus horarios (paso «Horario» de la guía)."""
        self.horario_confirmado_en = timezone.now()
        self.save(update_fields=['horario_confirmado_en', 'actualizado_en'])

    @classmethod
    def de(cls, empresa):
        ajustes, _ = cls.objects.get_or_create(empresa=empresa)
        return ajustes


class ZonaEnvio(models.Model):
    """Zona o barrio de entrega con una tarifa fija (tienda T3, S6): rápido, sin mapas de pago."""
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='zonas_envio')
    nombre = models.CharField('Zona o barrio', max_length=80)
    costo = models.DecimalField('Tarifa de envío', max_digits=8, decimal_places=2,
                                validators=[MinValueValidator(Decimal('0'))])
    activa = models.BooleanField('Activa', default=True)
    orden = models.PositiveSmallIntegerField('Orden', default=0)

    class Meta:
        verbose_name = 'zona de envío'
        verbose_name_plural = 'zonas de envío'
        ordering = ['orden', 'nombre']
        constraints = [
            models.UniqueConstraint(Lower('nombre'), 'empresa', name='empresas_zona_nombre_unico_por_empresa'),
        ]

    def __str__(self):
        return f'{self.nombre} (${self.costo})'

    @classmethod
    def activas_de(cls, empresa):
        return cls.objects.filter(empresa=empresa, activa=True)


class PlantillaCorreo(models.Model):
    """Referidos R0a (S10): textos de los correos transaccionales, administrados por el superadmin.

    El cuerpo es texto con variables entre llaves ({nombre}, {tienda}, {codigo}, {premio}, {vence},
    {formas_canje}). No admite HTML ni etiquetas de plantilla: el sistema lo escapa y lo pone en un diseño
    fijo, sin imágenes, con un botón opcional. Sin plantilla guardada se usa la de fábrica.
    """
    CLAVE_CHOICES = [
        ('verificacion_correo', 'Verificación del correo'),
        ('premio_ganado', 'Premio ganado'),
        ('recordatorio_premio', 'Recordatorio de premio sin canjear'),
    ]
    clave = models.CharField('Correo', max_length=40, choices=CLAVE_CHOICES, unique=True)
    asunto = models.CharField('Asunto', max_length=150)
    cuerpo = models.TextField('Texto del correo', max_length=4000)
    texto_boton = models.CharField('Texto del botón', max_length=40, blank=True, default='')
    color = models.CharField('Color del botón', max_length=7, default='#4F46E5', validators=[validar_color_hex])
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'plantilla de correo'
        verbose_name_plural = 'plantillas de correo'

    def __str__(self):
        return self.get_clave_display()
