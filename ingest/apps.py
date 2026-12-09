from django.apps import AppConfig


class IngestConfig(AppConfig):
    name = "ingest"
    verbose_name = "Einfügen und Parser"

    def ready(self):
        # Import parser modules so they register themselves.
        from .parsers import load_all

        load_all()
