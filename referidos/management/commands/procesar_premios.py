"""Procesa los premios de referidos: libera verificaciones, manda recordatorios y marca vencidos (R3, S8, S10).

Es idempotente: se puede correr cada hora. Ejemplo para el cron de Hostinger (ver docs/Referidos - premios y cron.md):
    15 * * * * cd /RUTA/AL/PROYECTO && /RUTA/AL/ENTORNO/bin/python manage.py procesar_premios >> procesar_premios.log 2>&1
"""
from django.core.management.base import BaseCommand, CommandError

from empresas.models import Empresa
from empresas.modulos import empresa_tiene_modulo
from referidos import premios


class Command(BaseCommand):
    help = 'Libera verificaciones, manda recordatorios de premios y marca como vencidos los cupones que ya vencieron.'

    def add_arguments(self, parser):
        parser.add_argument('--empresa', help='Procesa solo la empresa con este slug.')

    def handle(self, *args, **opciones):
        empresas = Empresa.objects.filter(activa=True).order_by('pk')
        if opciones['empresa']:
            empresas = empresas.filter(slug=opciones['empresa'])
            if not empresas.exists():
                raise CommandError(f'No existe una empresa activa con el slug «{opciones["empresa"]}».')
        for empresa in empresas:
            if not empresa_tiene_modulo(empresa, 'referidos'):
                continue
            try:
                r = premios.procesar_empresa(empresa)
            except Exception as error:  # una empresa que falla no detiene a las demás
                self.stderr.write(f'{empresa.slug}: error ({type(error).__name__}).')
                continue
            self.stdout.write(f'{empresa.slug}: {r["liberados"]} premios liberados, '
                              f'{r["recordatorios"]} recordatorios, {r["vencidos"]} vencidos.')
