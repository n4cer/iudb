from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import Invite, User


class RegisterForm(UserCreationForm):
    class Meta:
        model = User
        fields = ["username", "home_planet"]
        labels = {"username": "Spielname"}
        help_texts = {"username": "Genau so wie im Spiel. Damit meldest du dich auch hier an."}


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["home_planet"]


class InviteForm(forms.Form):
    note = forms.CharField(label="Für wen / Notiz", max_length=100, required=False)
    role = forms.ChoiceField(label="Rolle", choices=User.Role.choices, initial=User.Role.MEMBER)
    days = forms.IntegerField(label="Gültig (Tage)", min_value=1, max_value=30, initial=7)


class MemberEditForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["role", "is_active", "home_planet", "notes"]
        labels = {"is_active": "Konto aktiv"}

    def __init__(self, *args, acting_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.acting_user = acting_user

    def clean(self):
        data = super().clean()
        if self.instance.pk == getattr(self.acting_user, "pk", None):
            if data.get("role") != User.Role.ADMIN or not data.get("is_active"):
                raise forms.ValidationError("Du kannst dir selbst nicht die Admin-Rechte entziehen.")
        if self.instance.role == User.Role.ADMIN and (data.get("role") != User.Role.ADMIN or not data.get("is_active")):
            remaining = User.objects.filter(role=User.Role.ADMIN, is_active=True).exclude(pk=self.instance.pk)
            if not remaining.exists():
                raise forms.ValidationError("Es muss mindestens ein aktiver Admin bleiben.")
        return data


__all__ = ["RegisterForm", "ProfileForm", "InviteForm", "MemberEditForm", "Invite"]
