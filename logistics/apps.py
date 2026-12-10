from django.apps import AppConfig


class LogisticsConfig(AppConfig):
    name = "logistics"
    verbose_name = "Bestellungen"

    def ready(self):
        from . import handlers  # noqa: F401
