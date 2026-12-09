from django.apps import AppConfig


class TechtreeConfig(AppConfig):
    name = "techtree"
    verbose_name = "Techtree"

    def ready(self):
        from . import handlers  # noqa: F401
