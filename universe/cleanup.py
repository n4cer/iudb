"""Retention of the player score history (see core/cleanup.py)."""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from core.cleanup import cleanup_task, delete_pks


@cleanup_task("scores", "Ältere Punktestände (auf einen pro Tag ausgedünnt)")
def thin_scores(now, dry_run):
    """Keep every score of the last ``IUDB_SCORE_FULL_DAYS`` days; before that only the last
    one per player, category and (local) day.

    Re-parsing an old ranking paste adds its scores again; the next run thins them again.
    """
    from .models import PlayerScore

    days = settings.IUDB_SCORE_FULL_DAYS
    if days <= 0:
        return 0
    old = PlayerScore.objects.filter(recorded_at__lt=now - timedelta(days=days)).order_by("-recorded_at", "-pk")
    seen, drop = set(), []
    for pk, player_id, category, recorded_at in old.values_list("pk", "player_id", "category", "recorded_at"):
        key = (player_id, category, timezone.localdate(recorded_at))
        if key in seen:
            drop.append(pk)
        else:
            seen.add(key)
    return delete_pks(PlayerScore, drop, dry_run)
