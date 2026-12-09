"""Single-line logfmt output for log collectors (Loki, Vector, ...)."""

import re

_PLAIN = re.compile(r"^[^\s\"=\\]+$")


def logfmt_value(value) -> str:
    """Quote a value if it is empty or contains spaces, quotes, ``=`` or backslashes.

    Newlines are escaped, so a value can never start a second log line or fake another field.
    """
    text = "" if value is None else str(value)
    if _PLAIN.match(text):
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def logfmt(prefix: str, **fields) -> str:
    """``prefix key=value key="value with spaces"`` in the given field order."""
    parts = [prefix] + [f"{key}={logfmt_value(value)}" for key, value in fields.items()]
    return " ".join(parts)
