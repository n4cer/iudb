"""Connects parser results to the domain apps.

A parser returns ``ParsedRecord`` objects with a ``kind``. The domain apps (scans,
techtree) register a handler for their ``kind`` that stores the record. This way
``ingest`` knows no domain models and new modules plug in easily.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Outcome:
    status: str  # created / updated / unchanged / duplicate / skipped / error
    message: str = ""
    url: str = ""


STATUS_LABELS = {
    "created": "neu",
    "updated": "aktualisiert",
    "unchanged": "unverändert",
    "duplicate": "schon vorhanden",
    "skipped": "übersprungen",
    "error": "Fehler",
}

_HANDLERS: dict[str, Callable] = {}


def handles(kind: str):
    def decorator(func):
        _HANDLERS[kind] = func
        return func

    return decorator


def get_handler(kind: str):
    return _HANDLERS.get(kind)
