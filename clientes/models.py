import re

from django.db import models
from django.utils import timezone
from django.db.models.functions import Lower
from empresas.fields import EncryptedTextField
from empresas.models import Empresa

class Cliente(models.Model):
    """
    Modelo de Cliente con soporte multitenant.
    Un cliente puede pertenecer a varias empresas (relación muchos a muchos).
    """
    nombre = models.CharField(max_length=200, verbose_name='Nombres completos')
    ruc_cedula = models.CharField(max_length=20, unique=True, verbose_name='Cédula o RUC')
    
    email = models.EmailField(blank=True, null=True, verbose_name='Correo electrónico')
    telefono = models.CharField(max_length=50, blank=True, null=True, verbose_name='Teléfono')
    direccion = models.TextField(blank=True, null=True, verbose_name='Dirección')
    
    # Soporte multitenant: un cliente puede realizar compras en múltiples negocios
    empresas = models.ManyToManyField(Empresa, related_name='clientes', blank=True)
    
    notas = models.TextField(blank=True, null=True, verbose_name='Notas')
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Cliente"
        verbose_name_plural = "Clientes"
        ordering = ['nombre']

    def __str__(self):
        return f"{self.nombre} - {self.ruc_cedula}"

    # Un cliente puede comprar en varias empresas: los totales siempre son por empresa.
    def cantidad_ventas(self, empresa):
        """Cantidad de ventas cobradas del cliente en la empresa indicada."""
        from ventas.models import ESTADOS_COBRADOS, Venta
        return Venta.objects.filter(cliente=self, empresa=empresa, estado__in=ESTADOS_COBRADOS).count()

    def total_compras(self, empresa):
        """Suma de las ventas cobradas del cliente en la empresa indicada (reportes y sorteos)."""
        from ventas.models import ESTADOS_COBRADOS, Venta
        from django.db.models import Sum
        return Venta.objects.filter(
            cliente=self, empresa=empresa, estado__in=ESTADOS_COBRADOS,
        ).aggregate(total=Sum('total'))['total'] or 0

def normalizar_telefono(texto):
    """Solo dígitos (y un «+» inicial): «098 765-4321» y «0987654321» son el mismo teléfono."""
    texto = (texto or '').strip()
    return ('+' if texto.startswith('+') else '') + re.sub(r'\D', '', texto)


def normalizar_cedula(valor):
    """Cédula, RUC o pasaporte sin espacios ni guiones y en mayúsculas: una sola forma para no duplicar cuentas."""
    return ''.join(c for c in (valor or '').upper() if c.isalnum())


class CuentaCliente(models.Model):
    """Cuenta de un comprador en la tienda online de UNA empresa (tienda T2, S3).

    No es un usuario del sistema (`auth.User`): nunca entra al panel. El correo es único por
    empresa, así que la misma persona tiene cuentas separadas en cada tienda donde compra.
    La sesión se guarda por tienda (ver `clientes.cuentas`).
    """
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='cuentas_clientes',
                                verbose_name='Empresa')
    nombre = models.CharField('Nombre', max_length=120)
    telefono = models.CharField('Teléfono', max_length=25, blank=True, default='')
    # Tienda T8: el cajero puede crear la cuenta solo con la cédula; el correo lo agrega el cliente si quiere.
    email = models.EmailField('Correo', blank=True, default='')
    cedula = models.CharField('Cédula', max_length=20, blank=True, default='')
    ORIGEN_CHOICES = [('tienda', 'Registro en la tienda'), ('cajero', 'Creada en caja')]
    origen = models.CharField('Origen', max_length=10, choices=ORIGEN_CHOICES, default='tienda')
    # Contraseña cifrada; vacía o inutilizable mientras una cuenta creada en caja no se activa.
    password = models.CharField('Contraseña (cifrada)', max_length=128)
    # Código de activación: un solo uso, vence, se guarda cifrado y se anula tras 5 intentos fallidos.
    codigo_activacion = EncryptedTextField('Código de activación', blank=True, default='')
    codigo_vence = models.DateTimeField('El código vence', null=True, blank=True)
    intentos_activacion = models.PositiveSmallIntegerField('Intentos fallidos de activación', default=0)
    # Referidos R0a: el cliente verifica su correo con un código de 6 dígitos (cifrado, vence, 5 intentos).
    email_verificado_en = models.DateTimeField('Correo verificado', null=True, blank=True)
    codigo_verificacion = EncryptedTextField('Código de verificación del correo', blank=True, default='')
    codigo_verificacion_vence = models.DateTimeField('El código de verificación vence', null=True, blank=True)
    intentos_verificacion = models.PositiveSmallIntegerField('Intentos fallidos de verificación', default=0)
    # Referidos R1b (S5, S8): código para invitar (único por empresa, se crea al pedirlo) y huella del dispositivo
    # (hash de IP + navegador, nunca el dato crudo) con la que se compara a los referidos.
    codigo_referido = models.CharField('Código de referido', max_length=8, blank=True, default='')
    huella_dispositivo = models.CharField('Huella del dispositivo', max_length=64, blank=True, default='')
    activa = models.BooleanField('Activa', default=True)
    # Tienda T3: registro libre. La cuenta queda inactiva y pendiente hasta que el cliente verifica el código del
    # correo; una pendiente que nadie verifica se descarta (ver `clientes.registro`). No es lo mismo que desactivada.
    pendiente_verificacion = models.BooleanField('Pendiente de verificar el correo', default=False)
    cliente = models.ForeignKey('clientes.Cliente', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='cuentas_tienda', verbose_name='Cliente para facturar')
    creado_en = models.DateTimeField('Creada', auto_now_add=True)
    ultimo_ingreso = models.DateTimeField('Último ingreso', null=True, blank=True)

    class Meta:
        verbose_name = 'cuenta de cliente de la tienda'
        verbose_name_plural = 'cuentas de clientes de la tienda'
        constraints = [
            models.UniqueConstraint(Lower('email'), 'empresa', condition=~models.Q(email=''),
                                    name='clientes_cuenta_email_unico_por_empresa'),
            # Tienda T8: una sola cuenta por cédula en cada tienda (cajero y registro usan la misma regla).
            models.UniqueConstraint(fields=['empresa', 'cedula'], condition=~models.Q(cedula=''),
                                    name='clientes_cuenta_cedula_unica_por_empresa'),
            models.UniqueConstraint(fields=['empresa', 'codigo_referido'], condition=~models.Q(codigo_referido=''),
                                    name='clientes_cuenta_codigo_referido_unico_por_empresa'),
        ]

    def __str__(self):
        return f'{self.nombre} ({self.email})'

    def save(self, *args, **kwargs):
        self.email = (self.email or '').strip().lower()
        self.cedula = normalizar_cedula(self.cedula)
        super().save(*args, **kwargs)

    @property
    def tiene_contrasena(self):
        from django.contrib.auth.hashers import is_password_usable
        return bool(self.password) and is_password_usable(self.password)


class DireccionEntrega(models.Model):
    """Dirección de entrega guardada de una cuenta de la tienda online (P2 T1: S2).

    Cuelga de `CuentaCliente` (y por ella de la empresa) para poder pasarla a un perfil global de comprador con
    una migración. Cada cuenta tiene como mucho una predeterminada.
    """
    MAXIMO_POR_CUENTA = 10

    cuenta = models.ForeignKey(CuentaCliente, on_delete=models.CASCADE, related_name='direcciones',
                               verbose_name='Cuenta')
    alias = models.CharField('Nombre de la dirección', max_length=60, help_text='Por ejemplo: Casa, Trabajo.')
    direccion = models.CharField('Dirección', max_length=250)
    zona = models.ForeignKey('empresas.ZonaEnvio', on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='direcciones_entrega', verbose_name='Zona de entrega')
    referencia = models.CharField('Referencia', max_length=200, blank=True, default='')
    # Ubicación opcional (P2 T5, S8): el cliente la escribe o la toma del GPS de su navegador. Siempre las dos o ninguna.
    latitud = models.DecimalField('Latitud', max_digits=9, decimal_places=6, null=True, blank=True)
    longitud = models.DecimalField('Longitud', max_digits=9, decimal_places=6, null=True, blank=True)
    predeterminada = models.BooleanField('Predeterminada', default=False)
    creado_en = models.DateTimeField('Creada', auto_now_add=True)
    actualizado_en = models.DateTimeField('Actualizada', auto_now=True)

    class Meta:
        verbose_name = 'dirección de entrega'
        verbose_name_plural = 'direcciones de entrega'
        ordering = ['-predeterminada', 'alias', 'id']
        constraints = [
            models.UniqueConstraint(fields=['cuenta'], condition=models.Q(predeterminada=True),
                                    name='clientes_direccion_una_predeterminada_por_cuenta'),
        ]

    def __str__(self):
        return f'{self.alias}: {self.direccion}'

    @property
    def empresa(self):
        return self.cuenta.empresa


class ConsentimientoCliente(models.Model):
    """Tienda T4 (S4, LOPDP): un consentimiento demostrable de una cuenta, por finalidad. Solo se agrega.

    Cada vez que la persona acepta se guarda una fila con la versión del texto, la fecha y la IP. Revocar no borra:
    marca `revocado_en`. Aceptar otra vez después de revocar agrega una fila nueva. Usar `clientes.consentimientos`.
    """
    TERMINOS = 'terminos_privacidad'
    PROMOCIONES = 'promociones'
    SORTEOS = 'sorteos_ranking'
    FINALIDAD_CHOICES = [
        (TERMINOS, 'Términos y política de privacidad'),
        (PROMOCIONES, 'Recibir promociones'),
        (SORTEOS, 'Sorteos y ranking de clientes'),
    ]
    cuenta = models.ForeignKey(CuentaCliente, on_delete=models.CASCADE, related_name='consentimientos')
    empresa = models.ForeignKey('empresas.Empresa', on_delete=models.CASCADE, related_name='consentimientos_clientes')
    finalidad = models.CharField('Finalidad', max_length=30, choices=FINALIDAD_CHOICES)
    version = models.CharField('Versión del texto', max_length=20)
    otorgado_en = models.DateTimeField('Otorgado', default=timezone.now)
    ip = models.CharField('IP', max_length=45, blank=True, default='')
    revocado_en = models.DateTimeField('Revocado', null=True, blank=True)

    class Meta:
        verbose_name = 'consentimiento de cliente'
        verbose_name_plural = 'consentimientos de clientes'
        ordering = ['-otorgado_en', '-id']
        indexes = [models.Index(fields=['cuenta', 'finalidad'])]

    def __str__(self):
        return f'{self.finalidad} de la cuenta {self.cuenta_id}'

    def save(self, *args, **kwargs):
        # Historial que solo se agrega: una fila existente únicamente puede marcarse como revocada.
        if self.pk and kwargs.get('update_fields') != ['revocado_en']:
            raise ValueError('El historial de consentimientos no se edita.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('El historial de consentimientos no se borra.')
