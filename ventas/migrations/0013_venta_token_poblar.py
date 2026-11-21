import uuid

from django.db import migrations

LOTE = 500


def asignar_tokens(apps, schema_editor):
    """Da un UUID propio a cada venta que aún no lo tiene (paso 2 de 3).

    Se genera en Python (uuid4) porque un default de modelo evaluaría un solo valor
    para todas las filas. Se trabaja por lotes de pk para no escribir con un cursor
    abierto sobre la misma tabla. Se puede repetir sin pisar tokens ya asignados.
    """
    Venta = apps.get_model('ventas', 'Venta')
    pendientes = Venta.objects.filter(token__isnull=True)
    ultimo_pk = 0
    while True:
        lote = list(pendientes.filter(pk__gt=ultimo_pk).order_by('pk').only('pk')[:LOTE])
        if not lote:
            break
        for venta in lote:
            venta.token = uuid.uuid4()
        Venta.objects.bulk_update(lote, ['token'])
        ultimo_pk = lote[-1].pk


def quitar_tokens(apps, schema_editor):
    """Reversa: vuelve a dejar los tokens vacíos (la 0012 elimina la columna al revertirla)."""
    apps.get_model('ventas', 'Venta').objects.update(token=None)


class Migration(migrations.Migration):

    dependencies = [
        ('ventas', '0012_venta_pedidos_campos'),
    ]

    operations = [
        migrations.RunPython(asignar_tokens, quitar_tokens),
    ]
