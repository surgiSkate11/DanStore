from django.db import migrations, models


class Migration(migrations.Migration):
    """S15: la entrega guarda fecha y hora (reemplaza `hora_entrega`, que solo guardaba la hora).

    La rama no se ha desplegado y `hora_entrega` nunca se llenó: no hay datos que convertir.
    """

    dependencies = [
        ('ventas', '0014_venta_token_unico'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='venta',
            name='hora_entrega',
        ),
        migrations.AddField(
            model_name='venta',
            name='fecha_hora_entrega',
            field=models.DateTimeField(blank=True, help_text='Obligatoria en pedidos (tienda y WhatsApp); la venta de mostrador no la usa.', null=True, verbose_name='Fecha y hora de entrega'),
        ),
    ]
