from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from .models import AuditEvent


@receiver(user_logged_in)
def log_login(sender, request, user, **kwargs):
    AuditEvent.log(request, "account.login", f"{user.username} angemeldet", user=user)
