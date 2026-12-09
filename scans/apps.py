from django.apps import AppConfig


class ScansConfig(AppConfig):
    name = "scans"
    verbose_name = "Sondierungen"

    def ready(self):
        from . import handlers  # noqa: F401
