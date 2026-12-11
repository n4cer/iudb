import json

from django import forms
from django.conf import settings

MAX_FILES = 10


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": ".json,application/json"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            return [single(item, initial) for item in data if item]
        return [single(data, initial)] if data else []


def _too_long(length: int) -> str:
    return f"zu lang (max. {settings.IUDB_MAX_PASTE_CHARS:,} Zeichen)".replace(",", ".")


class PasteForm(forms.Form):
    text = forms.CharField(
        label="Text aus dem Spiel",
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 18,
                "autofocus": True,
                "spellcheck": "false",
                # phones must not change the game text
                "autocomplete": "off",
                "autocorrect": "off",
                "autocapitalize": "off",
            }
        ),
        help_text=(
            "Im Spiel die Seite öffnen, Strg+A und Strg+C drücken, hier mit Strg+V einfügen. "
            "Am Handy: lange auf die Seite tippen, „Alles auswählen“ und „Kopieren“ wählen, "
            "dann hier lange tippen und „Einfügen“ wählen."
        ),
    )
    files = MultipleFileField(
        label="Oder JSON-Dateien hochladen",
        required=False,
        help_text="Antworten der Spiel-API, als Datei gespeichert (inoffiziell). Mehrere Dateien auf einmal möglich.",
    )

    def clean_text(self):
        text = self.cleaned_data["text"]
        if len(text) > settings.IUDB_MAX_PASTE_CHARS:
            raise forms.ValidationError(f"Der Text ist {_too_long(len(text))}.")
        return text

    def clean_files(self):
        uploads = self.cleaned_data["files"]
        if len(uploads) > MAX_FILES:
            raise forms.ValidationError(f"Höchstens {MAX_FILES} Dateien auf einmal.")
        texts = []
        for upload in uploads:
            # UTF-8 needs at most 4 bytes per character
            if upload.size > settings.IUDB_MAX_PASTE_CHARS * 4:
                raise forms.ValidationError(f"{upload.name}: Die Datei ist {_too_long(upload.size)}.")
            try:
                text = upload.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                raise forms.ValidationError(f"{upload.name}: Die Datei ist nicht UTF-8-kodiert.") from None
            if len(text) > settings.IUDB_MAX_PASTE_CHARS:
                raise forms.ValidationError(f"{upload.name}: Die Datei ist {_too_long(len(text))}.")
            try:
                parsed = json.loads(text)
            except ValueError:
                raise forms.ValidationError(f"{upload.name}: Die Datei enthält kein gültiges JSON.") from None
            if not isinstance(parsed, dict):
                raise forms.ValidationError(f"{upload.name}: Erwartet wird ein JSON-Objekt ({{…}}).")
            texts.append((upload.name, text))
        return texts

    def clean(self):
        cleaned = super().clean()
        if not self.errors and not (cleaned.get("text") or "").strip() and not cleaned.get("files"):
            raise forms.ValidationError("Bitte Text einfügen oder eine JSON-Datei auswählen.")
        return cleaned

    def texts(self) -> list[tuple[str, str]]:
        """(source, text) for everything submitted: the pasted text first, then the files."""
        items = [("Eingefügter Text", self.cleaned_data["text"])] if self.cleaned_data["text"].strip() else []
        return items + self.cleaned_data["files"]
