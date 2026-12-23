from django.apps import AppConfig


class MegasistemaConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'megasistema'
    verbose_name = 'Mega sistema'

    def ready(self):
        from . import signals  # noqa: F401 - conecta el cierre de vínculos al borrar una cuenta de negocio
