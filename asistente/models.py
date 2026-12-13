import re
import unicodedata
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

from empresas.fields import EncryptedTextField

MENSAJE_NUMERO = (
    'Ingresa el número de WhatsApp en formato internacional, solo dígitos '
    '(por ejemplo +593 99 123 4567): entre 8 y 15 dígitos.'
)


def normalizar_numero(valor):
    """Deja solo los dígitos de un número de WhatsApp ('+593 99 123 4567' -> '593991234567')."""
    return re.sub(r'\D', '', valor or '')


def validar_numero_dueno(valor):
    """Acepta dígitos con separadores comunes (+, espacios, guiones, puntos, paréntesis)."""
    valor = (valor or '').strip()
    if not re.fullmatch(r'\+?[\d\s().-]+', valor) or not 8 <= len(normalizar_numero(valor)) <= 15:
        raise ValidationError(MENSAJE_NUMERO, code='numero_invalido')


class CanalWhatsApp(models.Model):
    """Canal de WhatsApp Cloud API de un negocio (uno por empresa).

    Lo da de alta el superadmin a mano, junto al dueño (S7). El token se guarda cifrado
    (RS-03) y no debe salir en __str__, registros ni mensajes de error.
    """
    empresa = models.OneToOneField(
        'empresas.Empresa', on_delete=models.CASCADE, related_name='canal_whatsapp',
        verbose_name='Empresa',
    )
    phone_number_id = models.CharField(
        'ID del número de teléfono (Meta)', max_length=40, unique=True,
        validators=[RegexValidator(r'^\d+$', 'El ID del número de teléfono solo lleva dígitos.')],
    )
    token = EncryptedTextField('Token de acceso')
    numero_dueno = models.CharField(
        'Número de WhatsApp del dueño', max_length=25, validators=[validar_numero_dueno],
        help_text='Formato internacional, por ejemplo +593 99 123 4567. Se guarda solo con dígitos.',
    )
    activo = models.BooleanField('Activo', default=True)
    creado_en = models.DateTimeField('Creado', auto_now_add=True)
    actualizado_en = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        verbose_name = 'canal de WhatsApp'
        verbose_name_plural = 'canales de WhatsApp'

    def __str__(self):
        # Nunca incluir el token.
        return f'Canal de WhatsApp de {self.empresa}'

    def clean(self):
        super().clean()
        self.numero_dueno = normalizar_numero(self.numero_dueno)

    def save(self, *args, **kwargs):
        self.numero_dueno = normalizar_numero(self.numero_dueno)
        super().save(*args, **kwargs)

    @property
    def tiene_token(self):
        return bool(self.token)

    @classmethod
    def de_empresa(cls, empresa):
        """Canal activo de ESTA empresa, o None (sin canal, inactivo o empresa vacía)."""
        if empresa is None:
            return None
        return cls.objects.filter(empresa=empresa, activo=True).select_related('empresa').first()


class AvisoPedido(models.Model):
    """Un ciclo de aviso al dueño por un pedido pagado (4.3.0): queda registrado si salió o falló.

    El error está en español y nunca lleva el token (RS-03). Un aviso fallido no deshace el pedido.
    """
    ESTADO_CHOICES = [
        ('enviado', 'Enviado'),
        ('fallido', 'Fallido'),
    ]
    empresa = models.ForeignKey(
        'empresas.Empresa', on_delete=models.CASCADE, related_name='avisos_pedido', verbose_name='Empresa',
    )
    venta = models.ForeignKey(
        'ventas.Venta', on_delete=models.CASCADE, related_name='avisos_whatsapp', verbose_name='Pedido',
    )
    estado = models.CharField('Estado', max_length=10, choices=ESTADO_CHOICES)
    intentos = models.PositiveSmallIntegerField('Intentos', default=0)
    id_mensaje = models.CharField('ID del mensaje (WhatsApp)', max_length=120, blank=True, default='')
    error = models.TextField('Error', blank=True, default='')
    creado_en = models.DateTimeField('Creado', auto_now_add=True)
    actualizado_en = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        verbose_name = 'aviso de pedido'
        verbose_name_plural = 'avisos de pedido'
        ordering = ['-creado_en', '-id']

    def __str__(self):
        return f'Aviso del pedido {self.venta_id}: {self.get_estado_display()}'


# ---------------------------------------------------------------------------
# Fase 2: asistente de IA (preparado, apagado por defecto)
# ---------------------------------------------------------------------------

def normalizar_texto(texto):
    """Minúsculas y sin tildes, para comparar palabras clave ('ATENCIÓN' -> 'atencion')."""
    texto = unicodedata.normalize('NFKD', (texto or '').lower())
    return ''.join(c for c in texto if not unicodedata.combining(c))


class LimiteAsistentePlan(models.Model):
    """Qué incluye cada plan del asistente. Vive aquí para no tocar `empresas.Plan`."""
    plan = models.OneToOneField(
        'empresas.Plan', on_delete=models.CASCADE, related_name='limite_asistente', verbose_name='Plan',
    )
    incluye_asistente = models.BooleanField('Incluye el asistente', default=False)
    conversaciones_mes = models.PositiveIntegerField('Conversaciones al mes', default=0)
    tokens_dia = models.PositiveIntegerField('Tokens de IA por día', default=0)
    tokens_mes = models.PositiveIntegerField('Tokens de IA por mes', default=0)
    costo_mes_usd = models.DecimalField('Tope de gasto de IA al mes (US$)', max_digits=8, decimal_places=2,
                                        default=Decimal('0'))

    class Meta:
        verbose_name = 'límite del asistente por plan'
        verbose_name_plural = 'límites del asistente por plan'

    def __str__(self):
        return f'Asistente en el plan {self.plan}'


class ConfigAsistente(models.Model):
    """Configuración del asistente de una empresa. `habilitado` es el interruptor por empresa."""
    ORIGEN_CHOICES = [('plan', 'Incluido en el plan'), ('adicional', 'Adicional pagado')]
    MODO_CHOICES = [('consultas', 'Solo consultas'), ('pedidos', 'Solo pedidos'), ('ambos', 'Consultas y pedidos')]
    TONO_CHOICES = [('cercano', 'Cercano'), ('formal', 'Formal')]

    empresa = models.OneToOneField(
        'empresas.Empresa', on_delete=models.CASCADE, related_name='config_asistente', verbose_name='Empresa',
    )
    habilitado = models.BooleanField('Asistente habilitado', default=False)
    origen = models.CharField('Cómo se contrata', max_length=10, choices=ORIGEN_CHOICES, default='plan')
    modo = models.CharField('Qué hace', max_length=10, choices=MODO_CHOICES, default='consultas')
    tono = models.CharField('Tono', max_length=10, choices=TONO_CHOICES, default='cercano')
    saludo = models.TextField('Saludo', blank=True, default='')
    mensaje_fuera_horario = models.TextField('Mensaje fuera de horario', blank=True, default='')
    numero_derivacion = models.CharField(
        'WhatsApp para pasar con una persona', max_length=25, blank=True, default='',
        validators=[validar_numero_dueno],
    )
    usar_ia = models.BooleanField('Usar IA para texto libre', default=True)
    # Solo para el adicional (o para ajustar un caso puntual): si están vacíos, mandan los del plan.
    tokens_dia = models.PositiveIntegerField('Tokens por día (propio)', null=True, blank=True)
    tokens_mes = models.PositiveIntegerField('Tokens por mes (propio)', null=True, blank=True)
    costo_mes_usd = models.DecimalField('Tope de gasto al mes (propio, US$)', max_digits=8, decimal_places=2,
                                        null=True, blank=True)
    conversaciones_mes = models.PositiveIntegerField('Conversaciones al mes (propio)', null=True, blank=True)
    creado_en = models.DateTimeField('Creado', auto_now_add=True)
    actualizado_en = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        verbose_name = 'configuración del asistente'
        verbose_name_plural = 'configuraciones del asistente'

    def __str__(self):
        return f'Asistente de {self.empresa}'

    def save(self, *args, **kwargs):
        self.numero_derivacion = normalizar_numero(self.numero_derivacion)
        super().save(*args, **kwargs)

    @classmethod
    def de_empresa(cls, empresa):
        """Configuración de la empresa; la crea apagada si no existe."""
        config, _ = cls.objects.get_or_create(empresa=empresa)
        return config

    def _limite_plan(self):
        suscripcion = getattr(self.empresa, 'suscripcion', None)
        plan = getattr(suscripcion, 'plan', None)
        if plan is None:
            return None
        return LimiteAsistentePlan.objects.filter(plan=plan).first()

    def limites(self):
        """Límites efectivos: los propios si están cargados, si no los del plan, si no cero."""
        del_plan = self._limite_plan()
        resultado = {}
        for campo, cero in (('tokens_dia', 0), ('tokens_mes', 0), ('costo_mes_usd', Decimal('0')),
                            ('conversaciones_mes', 0)):
            propio = getattr(self, campo)
            if propio is not None:
                resultado[campo] = propio
            elif del_plan is not None:
                resultado[campo] = getattr(del_plan, campo)
            else:
                resultado[campo] = cero
        return resultado

    def esta_activo(self):
        """Atiende solo con: interruptor global + interruptor de la empresa + plan o adicional + acceso vigente."""
        from .conf import asistente_activo
        if not (asistente_activo() and self.habilitado and self.empresa.acceso_activo):
            return False
        if self.origen == 'adicional':
            return True
        del_plan = self._limite_plan()
        return bool(del_plan and del_plan.incluye_asistente)


class RespuestaGuardada(models.Model):
    """Respuesta que carga el dueño. Las de `en_menu` salen como botones o filas de lista (sin IA)."""
    empresa = models.ForeignKey(
        'empresas.Empresa', on_delete=models.CASCADE, related_name='respuestas_asistente', verbose_name='Empresa',
    )
    titulo = models.CharField('Título', max_length=24,
                              help_text='Texto del botón: hasta 20 caracteres si va en el menú.')
    palabras_clave = models.CharField('Palabras clave', max_length=300, blank=True, default='',
                                      help_text='Separadas por comas. Ej.: horario, abren, atención')
    respuesta = models.TextField('Respuesta', max_length=4096)
    en_menu = models.BooleanField('Mostrar en el menú', default=True)
    orden = models.PositiveSmallIntegerField('Orden', default=0)
    activa = models.BooleanField('Activa', default=True)

    class Meta:
        verbose_name = 'respuesta guardada'
        verbose_name_plural = 'respuestas guardadas'
        ordering = ['orden', 'id']
        constraints = [
            models.UniqueConstraint(fields=['empresa', 'titulo'], name='asistente_respuesta_titulo_por_empresa'),
        ]

    def __str__(self):
        return self.titulo

    def clean(self):
        super().clean()
        if self.en_menu and len(self.titulo or '') > 20:
            raise ValidationError({'titulo': 'Un botón de WhatsApp admite hasta 20 caracteres.'})

    def coincide(self, texto):
        texto = normalizar_texto(texto)
        claves = [normalizar_texto(c).strip() for c in self.palabras_clave.split(',')]
        return any(c and c in texto for c in claves)


class MensajeRecibido(models.Model):
    """Mensaje entrante del webhook. `wamid` único: Meta reintenta y no hay que responder dos veces."""
    RESPUESTA_CHOICES = [
        ('pendiente', 'Pendiente'), ('menu', 'Menú'), ('guardada', 'Respuesta guardada'), ('ia', 'IA'),
        ('derivado', 'Pasado a una persona'), ('ignorado', 'Ignorado'),
    ]
    empresa = models.ForeignKey(
        'empresas.Empresa', on_delete=models.CASCADE, related_name='mensajes_asistente', verbose_name='Empresa',
    )
    wamid = models.CharField('ID del mensaje (WhatsApp)', max_length=200, unique=True)
    numero = models.CharField('Número del cliente', max_length=25)
    tipo = models.CharField('Tipo', max_length=20)
    texto = models.TextField('Texto', blank=True, default='')
    respondido_con = models.CharField('Respondido con', max_length=10, choices=RESPUESTA_CHOICES,
                                      default='pendiente')
    creado_en = models.DateTimeField('Recibido', auto_now_add=True)

    class Meta:
        verbose_name = 'mensaje recibido'
        verbose_name_plural = 'mensajes recibidos'
        ordering = ['-creado_en', '-id']
        indexes = [models.Index(fields=['empresa', 'numero', 'creado_en'], name='asistente_msj_emp_num')]

    def __str__(self):
        return f'Mensaje {self.wamid}'


class ConsumoIA(models.Model):
    """Una llamada al proveedor de IA: tokens, costo estimado y resultado, por empresa."""
    RESULTADO_CHOICES = [('ok', 'Correcto'), ('error', 'Error'), ('limite', 'Bloqueado por límite')]
    empresa = models.ForeignKey(
        'empresas.Empresa', on_delete=models.CASCADE, related_name='consumos_ia', verbose_name='Empresa',
    )
    proveedor = models.CharField('Proveedor', max_length=40)
    modelo = models.CharField('Modelo', max_length=80)
    tokens_entrada = models.PositiveIntegerField('Tokens de entrada', default=0)
    tokens_salida = models.PositiveIntegerField('Tokens de salida', default=0)
    costo_usd = models.DecimalField('Costo estimado (US$)', max_digits=12, decimal_places=6, default=Decimal('0'))
    duracion_ms = models.PositiveIntegerField('Duración (ms)', default=0)
    resultado = models.CharField('Resultado', max_length=10, choices=RESULTADO_CHOICES)
    creado_en = models.DateTimeField('Fecha', default=timezone.now, db_index=True)

    class Meta:
        verbose_name = 'consumo de IA'
        verbose_name_plural = 'consumos de IA'
        ordering = ['-creado_en', '-id']
        indexes = [models.Index(fields=['empresa', 'creado_en'], name='asistente_consumo_emp_fecha')]

    def __str__(self):
        return f'{self.proveedor} {self.tokens_entrada}+{self.tokens_salida} tokens'
