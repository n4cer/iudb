from django.db.utils import DatabaseError

from .models import SiteSettings
from .navigation import Menu
from .version import iudb_commit, iudb_version


def site(request):
    try:
        settings_obj = SiteSettings.load()
    except DatabaseError:  # e.g. before the first migration
        settings_obj = SiteSettings()
    user = getattr(request, "user", None)
    # Do not call it "site": Django's LoginView already uses that name.
    return {
        "alliance": settings_obj,
        "iudb_version": iudb_version(),
        "iudb_commit": iudb_commit(),
        "nav": Menu(user, request.path) if user is not None and user.is_authenticated else None,
    }
