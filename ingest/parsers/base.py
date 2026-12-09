from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ParsedRecord:
    """One record from a text, e.g. a geo scan or a research item."""

    kind: str  # handler key, e.g. "geo_scan" or "tech_item"
    label: str  # for display, e.g. "Geoscan 3:42:3"
    data: dict
    warnings: list[str] = field(default_factory=list)


@dataclass
class ParseResult:
    records: list[ParsedRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Parser:
    """Base class. Bump ``version`` whenever the output changes (e.g. after a game update)."""

    key: str = ""
    label: str = ""
    version: int = 1

    def recognize(self, text: str) -> float:
        """0 = no match, 1 = certain match. The parser with the highest score wins."""
        raise NotImplementedError

    def parse(self, text: str) -> ParseResult:
        raise NotImplementedError


_REGISTRY: dict[str, Parser] = {}


def register(cls):
    instance = cls()
    if not instance.key:
        raise ValueError(f"{cls.__name__} braucht einen key")
    _REGISTRY[instance.key] = instance
    return cls


def all_parsers() -> list[Parser]:
    return list(_REGISTRY.values())


def get_parser(key: str) -> Parser | None:
    return _REGISTRY.get(key)


def detect(text: str) -> Parser | None:
    best, best_score = None, 0.0
    for parser in _REGISTRY.values():
        try:
            score = parser.recognize(text)
        except Exception:  # a broken parser must not block submitting
            score = 0.0
        if score > best_score:
            best, best_score = parser, score
    return best
