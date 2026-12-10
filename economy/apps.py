from django.apps import AppConfig


class EconomyConfig(AppConfig):
    name = "economy"
    verbose_name = "Wirtschaft"

    def ready(self):
        from . import handlers  # noqa: F401
