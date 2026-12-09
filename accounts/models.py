import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from core.net import client_ip


class User(AbstractUser):
    """Alliance member. The username is the in-game name."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        MEMBER = "member", "Mitglied"
        GUEST = "guest", "Gast (nur lesen)"

    role = models.CharField("Rolle", max_length=10, choices=Role.choices, default=Role.MEMBER)
    home_planet = models.CharField("Heimatplanet", max_length=20, blank=True, help_text="Koordinaten, z. B. 2:99:3")
    notes = models.TextField("Notizen (nur für Admins)", blank=True)

    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = "Mitglied"
        verbose_name_plural = "Mitglieder"
        ordering = ["username"]

    def save(self, *args, **kwargs):
        # Alliance admins may also use the technical Django admin.
        if self.is_superuser:
            self.role = self.Role.ADMIN
        self.is_staff = self.role == self.Role.ADMIN
        super().save(*args, **kwargs)

    @property
    def is_alliance_admin(self):
        return self.is_active and (self.is_superuser or self.role == self.Role.ADMIN)

    @property
    def can_submit(self):
        """May submit pastes (everyone except guests)."""
        return self.is_active and self.role in (self.Role.ADMIN, self.Role.MEMBER)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Invite(models.Model):
    """Invite link. Only the token hash is stored; the link is shown once."""

    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    role = models.CharField("Rolle", max_length=10, choices=User.Role.choices, default=User.Role.MEMBER)
    note = models.CharField("Für wen / Notiz", max_length=100, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField("Gültig bis")
    used_by = models.OneToOneField(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="invite")
    used_at = models.DateTimeField(null=True, blank=True)
    revoked = models.BooleanField("Widerrufen", default=False)

    class Meta:
        verbose_name = "Einladung"
        verbose_name_plural = "Einladungen"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Einladung {self.note or self.pk} ({self.get_role_display()})"

    @classmethod
    def create(cls, *, created_by, role=User.Role.MEMBER, note="", days=7):
        token = secrets.token_urlsafe(32)
        invite = cls.objects.create(
            token_hash=_hash_token(token),
            role=role,
            note=note,
            created_by=created_by,
            expires_at=timezone.now() + timedelta(days=days),
        )
        return invite, token

    @classmethod
    def find_valid(cls, token):
        invite = cls.objects.filter(token_hash=_hash_token(token)).first()
        if invite and invite.is_valid:
            return invite
        return None

    @property
    def is_valid(self):
        return not self.revoked and self.used_by_id is None and self.expires_at > timezone.now()

    @property
    def status(self):
        if self.used_by_id:
            return "benutzt"
        if self.revoked:
            return "widerrufen"
        if self.expires_at <= timezone.now():
            return "abgelaufen"
        return "offen"


class AuditEvent(models.Model):
    """Who did what and when (invites, roles, pastes, settings)."""

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    action = models.CharField(max_length=50, db_index=True)
    message = models.CharField(max_length=250)
    ip_address = models.CharField(max_length=45, blank=True)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Protokolleintrag"
        verbose_name_plural = "Protokoll"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%d.%m.%Y %H:%M} {self.action}"

    @classmethod
    def log(cls, request, action, message, data=None, user=None):
        if user is None and request is not None and request.user.is_authenticated:
            user = request.user
        safe_data = {k: str(v) for k, v in (data or {}).items()}
        return cls.objects.create(
            user=user,
            action=action,
            message=message[:250],
            ip_address=client_ip(request) if request is not None else "",
            data=safe_data,
        )
