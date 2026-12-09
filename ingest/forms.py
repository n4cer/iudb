from django import forms
from django.conf import settings


class PasteForm(forms.Form):
    text = forms.CharField(
        label="Text aus dem Spiel",
        widget=forms.Textarea(attrs={"rows": 18, "autofocus": True, "spellcheck": "false"}),
        help_text="Im Spiel die Seite öffnen, Strg+A und Strg+C drücken, hier mit Strg+V einfügen.",
    )

    def clean_text(self):
        text = self.cleaned_data["text"]
        if len(text) > settings.IUDB_MAX_PASTE_CHARS:
            raise forms.ValidationError(
                f"Der Text ist zu lang (max. {settings.IUDB_MAX_PASTE_CHARS:,} Zeichen).".replace(",", ".")
            )
        if not text.strip():
            raise forms.ValidationError("Bitte Text einfügen.")
        return text
