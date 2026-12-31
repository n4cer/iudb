"""Links to a new order for what a plan is short of; the member checks and sends the form."""

from urllib.parse import urlencode

from django.urls import reverse

from economy.models import PLAYER_WIDE
from ingest.parsers.util import parse_coords
from logistics.models import NOT_TRANSPORTABLE

from .evaluate import Evaluation


def order_url(result: Evaluation, purpose: str) -> str:
    """ "" when nothing is missing that can be sent. The planet is filled in if all open goals
    name the same one; otherwise the form suggests the home planet."""
    skip = NOT_TRANSPORTABLE | PLAYER_WIDE
    params = {row.key: row.missing for row in result.resources if row.missing and row.key not in skip}
    places = {state.goal.planet for state in result.goals if state.steps}
    return order_link(params, places.pop() if len(places) == 1 else "", purpose)


def order_link(amounts: dict[str, int], place: str, purpose: str) -> str:
    """The form filled in with amounts by resource key; "" without any."""
    if not amounts:
        return ""
    params = dict(amounts)
    if parse_coords(place):
        params["ziel"] = place
    return f"{reverse('order_create')}?{urlencode(params | {'zweck': purpose[:100]})}"
