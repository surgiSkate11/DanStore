from django.db import migrations, models


class Migration(migrations.Migration):
    """Campos de pedido en Venta (Sprint 1, S2 y S3). Paso 1 de 3 para `token`.

    Las columnas con valor por defecto constante dejan a las ventas existentes como
    mostrador / retiro / completada. `token` se crea nullable y sin unique: lo
    llena la 0013 y la 0014 lo hace único (esquema y datos en migraciones separadas).
    """

    dependencies = [
        ('ventas', '0011_venta_token_envio'),
    ]

    operations = [
        migrations.AddField(
            model_name='venta',
            name='canal',
            field=models.CharField(choices=[('mostrador', 'Mostrador'), ('tienda', 'Tienda en línea'), ('whatsapp', 'WhatsApp')], default='mostrador', max_length=20, verbose_name='Canal'),
        ),
        migrations.AddField(
            model_name='venta',
            name='tipo_entrega',
            field=models.CharField(choices=[('retiro', 'Retiro en el local'), ('domicilio', 'Entrega a domicilio')], default='retiro', max_length=20, verbose_name='Tipo de entrega'),
        ),
        migrations.AddField(
            model_name='venta',
            name='hora_entrega',
            field=models.TimeField(blank=True, null=True, verbose_name='Hora de entrega'),
        ),
        migrations.AddField(
            model_name='venta',
            name='telefono_contacto',
            field=models.CharField(blank=True, default='', max_length=30, verbose_name='Teléfono de contacto'),
        ),
        migrations.AddField(
            model_name='venta',
            name='direccion_entrega',
            field=models.TextField(blank=True, default='', help_text='Obligatoria solo para entrega a domicilio.', verbose_name='Dirección de entrega'),
        ),
        migrations.AddField(
            model_name='venta',
            name='token',
            field=models.UUIDField(blank=True, editable=False, null=True, verbose_name='Token del pedido'),
        ),
        migrations.AlterField(
            model_name='venta',
            name='estado',
            field=models.CharField(choices=[('completada', 'Completada'), ('anulada', 'Anulada'), ('pendiente_pago', 'Pendiente de pago'), ('pagado', 'Pagado'), ('en_preparacion', 'En preparación'), ('listo', 'Listo')], default='completada', max_length=20, verbose_name='Estado'),
        ),
    ]
