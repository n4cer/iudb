from core.models import SiteSettings

ICE_PREFIX = "eis"


def rate(scan, settings_obj: SiteSettings | None = None):
    """Rating of a geo scan as (key, label). Thresholds are configurable."""
    if scan is None:
        return ("none", "–")
    settings_obj = settings_obj or SiteSettings.load()
    life = scan.life_conditions
    if not life and (scan.planet_type or "").strip().lower().startswith(ICE_PREFIX):
        return ("ice", "Eisquelle")
    if life is None:
        return ("none", "–")
    if life >= settings_obj.rating_very_good_min:
        return ("very-good", "sehr gut")
    if life >= settings_obj.rating_medium_min:
        return ("medium", "mittel")
    return ("weak", "schwach")
