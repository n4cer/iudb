from django import template

register = template.Library()

DIP_LABELS = {"own": "eigene", "ally": "Bündnis", "nap": "NAP", "war": "Krieg", "": ""}


@register.filter
def dip_label(status):
    """Short German label for a diplomacy key."""
    return DIP_LABELS.get(status or "", "")
