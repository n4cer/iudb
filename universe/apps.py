from django.apps import AppConfig


class UniverseConfig(AppConfig):
    name = "universe"
    verbose_name = "Universum"

    def ready(self):
        from . import handlers  # noqa: F401
