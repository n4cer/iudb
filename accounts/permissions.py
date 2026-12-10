from functools import wraps

from django.core.exceptions import PermissionDenied


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_alliance_admin:
            raise PermissionDenied("Nur für Admins.")
        return view(request, *args, **kwargs)

    return wrapper


def submit_required(view):
    """For pages that add or change data (no guests)."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.can_submit:
            raise PermissionDenied("Gäste können nur lesen.")
        return view(request, *args, **kwargs)

    return wrapper


def manager_required(view):
    """For member management: alliance admins and HP/HC."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.can_manage_members:
            raise PermissionDenied("Nur für Admins, HP und HC.")
        return view(request, *args, **kwargs)

    return wrapper


def economy_required(view):
    """For production, stocks and transfers: no guests unless the site settings allow it."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.can_see_economy:
            raise PermissionDenied("Wirtschaftsdaten sind für Gäste nicht freigegeben.")
        return view(request, *args, **kwargs)

    return wrapper
