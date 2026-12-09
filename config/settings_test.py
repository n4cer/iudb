"""Settings for the test suite (pytest)."""

import os

os.environ.setdefault("IUDB_TESTING", "1")

from .settings import *  # noqa: E402,F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # faster, tests only

# WhiteNoise warns in tests because collectstatic has not run.
MIDDLEWARE = [m for m in MIDDLEWARE if "whitenoise" not in m]  # noqa: F405
