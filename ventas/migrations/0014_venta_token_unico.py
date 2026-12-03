import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    """Paso 3 de 3: `token` obligatorio y único, ya con todas las filas pobladas."""

    dependencies = [
        ('ventas', '0013_venta_token_poblar'),
    ]

    operations = [
        migrations.AlterField(
            model_name='venta',
            name='token',
            field=models.UUIDField(default=uuid.uuid4, editable=False, help_text='Identifica la página pública del pedido; nunca se usa el id numérico.', unique=True, verbose_name='Token del pedido'),
        ),
    ]
