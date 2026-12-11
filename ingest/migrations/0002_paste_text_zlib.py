"""Store large pasted texts compressed.

The column ``raw_text`` keeps its name; only the model field is renamed to ``text_plain`` (the
model offers ``raw_text`` as a property). Existing texts of at least ``COMPRESS_MIN_BYTES`` are
moved into the new ``text_zlib`` column; the reverse migration restores them.
"""

import zlib

from django.db import migrations, models

COMPRESS_MIN_BYTES = 8 * 1024  # same value as ingest.models.COMPRESS_MIN_BYTES at the time of writing


def compress_large(apps, schema_editor):
    Paste = apps.get_model("ingest", "Paste")
    for paste in Paste.objects.filter(text_zlib__isnull=True).only("pk", "text_plain").iterator(chunk_size=50):
        data = paste.text_plain.encode("utf-8")
        if len(data) >= COMPRESS_MIN_BYTES:
            Paste.objects.filter(pk=paste.pk).update(text_plain="", text_zlib=zlib.compress(data, 9))


def decompress_all(apps, schema_editor):
    Paste = apps.get_model("ingest", "Paste")
    for paste in Paste.objects.filter(text_zlib__isnull=False).only("pk", "text_zlib").iterator(chunk_size=50):
        text = zlib.decompress(bytes(paste.text_zlib)).decode("utf-8")
        Paste.objects.filter(pk=paste.pk).update(text_plain=text, text_zlib=None)


class Migration(migrations.Migration):
    dependencies = [
        ("ingest", "0001_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RenameField(model_name="paste", old_name="raw_text", new_name="text_plain"),
                migrations.AlterField(
                    model_name="paste",
                    name="text_plain",
                    field=models.TextField(blank=True, db_column="raw_text", verbose_name="Text"),
                ),
            ],
            database_operations=[],
        ),
        migrations.AddField(
            model_name="paste",
            name="text_zlib",
            field=models.BinaryField(blank=True, editable=False, null=True, verbose_name="Text (komprimiert)"),
        ),
        migrations.RunPython(compress_large, decompress_all),
    ]
