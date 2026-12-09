from django.conf import settings


def client_ip(request):
    """Client IP for login throttling and the audit log.

    Without a proxy REMOTE_ADDR is used. Behind N trusted reverse proxies
    (IUDB_PROXY_COUNT=N) the N-th entry from the right of X-Forwarded-For is used.
    Entries further left can be forged by the client.
    """
    count = getattr(settings, "IUDB_PROXY_COUNT", 0)
    remote = request.META.get("REMOTE_ADDR", "")
    if count <= 0:
        return remote
    forwarded = [part.strip() for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if part.strip()]
    if len(forwarded) >= count:
        return forwarded[-count]
    return remote
