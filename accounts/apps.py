from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"
    verbose_name = "Mitglieder"

    def ready(self):
        from . import handlers, signals  # noqa: F401
