"""Utilidades compartidas por las pruebas de aislamiento entre empresas."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone

from empresas.models import Empresa, Plan, SuscripcionEmpresa
from empresas.modulos import CODIGOS_MODULOS
from usuarios.models import ModuloSaaS, UserProfile


def plan_con_modulos(*codigos, nombre=None):
    """Plan con los módulos indicados (todos si no se indica ninguno). Lote 3a: el plan manda."""
    codigos = codigos or CODIGOS_MODULOS
    # Plan.nombre es varchar(50): PostgreSQL rechaza más (SQLite no lo valida). Se corta el nombre ya elegido.
    nombre_plan = nombre or f"Plan {'+'.join(codigos)}"
    plan = Plan.objects.create(nombre=nombre_plan[:50])
    plan.modulos.set([ModuloSaaS.objects.get_or_create(codigo=c, defaults={'nombre': c.title()})[0] for c in codigos])
    return plan


def dar_plan_completo(empresa, dias=30):
    """Suscripción vigente con un plan que incluye todos los módulos (para pruebas que crean la empresa a mano)."""
    ahora = timezone.now()
    SuscripcionEmpresa.objects.update_or_create(empresa=empresa, defaults={
        'plan': plan_con_modulos(), 'fecha_inicio': ahora, 'fecha_vencimiento': ahora + timedelta(days=dias)})


def crear_empresa_con_dueno(slug, suscripcion=True, plan=None):
    """Empresa con dueño y, por defecto, una suscripción vigente de 30 días.

    Una empresa sin suscripción queda suspendida (S7), así que la mayoría de las
    pruebas necesitan una; las de suspensión pasan suscripcion=False. Su plan incluye todos
    los módulos salvo que se pase otro `plan` (Lote 3a).
    """
    empresa = Empresa.objects.create(nombre=slug.title(), slug=slug)
    if suscripcion:
        ahora = timezone.now()
        SuscripcionEmpresa.objects.create(
            empresa=empresa, plan=plan or plan_con_modulos(nombre=f'Completo {slug}'),
            fecha_inicio=ahora, fecha_vencimiento=ahora + timedelta(days=30),
        )
    user = User.objects.create_user(username=f'dueno_{slug}', password='Clave-prueba-123')
    UserProfile.objects.update_or_create(user=user, defaults={'empresa': empresa, 'rol': 'owner'})
    return empresa, user
