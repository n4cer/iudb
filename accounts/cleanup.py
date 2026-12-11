"""Retention of logs and sessions (see core/cleanup.py)."""

from datetime import timedelta

from django.conf import settings

from core.cleanup import cleanup_task, delete_in_chunks


@cleanup_task("audit", "Protokolleinträge (Audit-Log)")
def cleanup_audit(now, dry_run):
    from .models import AuditEvent

    days = settings.IUDB_KEEP_AUDIT_DAYS
    if days <= 0:
        return 0
    return delete_in_chunks(AuditEvent.objects.filter(created_at__lt=now - timedelta(days=days)), dry_run)


@cleanup_task("login_log", "Login-Protokolle und alte Fehlversuche")
def cleanup_login_log(now, dry_run):
    from axes.models import AccessAttempt, AccessFailureLog, AccessLog

    days = settings.IUDB_KEEP_LOGIN_LOG_DAYS
    if days <= 0:
        return 0
    cutoff = now - timedelta(days=days)
    return sum(
        delete_in_chunks(model.objects.filter(attempt_time__lt=cutoff), dry_run)
        for model in (AccessLog, AccessFailureLog, AccessAttempt)
    )


@cleanup_task("sessions", "Abgelaufene Sitzungen")
def cleanup_sessions(now, dry_run):
    from django.contrib.sessions.models import Session

    return delete_in_chunks(Session.objects.filter(expire_date__lt=now), dry_run)
