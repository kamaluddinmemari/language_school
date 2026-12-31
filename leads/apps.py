from django.apps import AppConfig


class LeadsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'leads'

    def ready(self):
        from .no_answer import connect
        connect()
        from .level_history import connect as connect_levels
        connect_levels()
