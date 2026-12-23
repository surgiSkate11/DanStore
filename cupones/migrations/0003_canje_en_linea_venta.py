import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('cupones', '0002_aviso_de_premio_visto'),
        ('ventas', '0022_entrega_lo_antes_posible'),
    ]

    operations = [
        migrations.AddField(
            model_name='cupon',
            name='venta',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='cupones_canjeados', to='ventas.venta'),
        ),
    ]
