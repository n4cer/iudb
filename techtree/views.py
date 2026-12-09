from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from accounts.permissions import submit_required

from .graph import ancestors, graph_json, plan_for
from .models import OwnedTech, Requirement, TechItem


def tech_list(request):
    items = TechItem.objects.all()
    kind = request.GET.get("kind")
    if kind in TechItem.Kind.values:
        items = items.filter(kind=kind)
    category = request.GET.get("category")
    if category:
        items = items.filter(category=category)
    query = request.GET.get("q", "").strip()
    if query:
        items = items.filter(Q(name__icontains=query) | Q(description__icontains=query))
    owned = set(OwnedTech.objects.filter(user=request.user).values_list("item_id", flat=True))
    categories = (
        TechItem.objects.exclude(category="").order_by("category").values_list("category", flat=True).distinct()
    )
    return render(
        request,
        "techtree/tech_list.html",
        {
            "items": items.order_by("kind", "category", "name"),
            "kinds": TechItem.Kind.choices,
            "categories": categories,
            "owned": owned,
            "placeholder_count": TechItem.objects.filter(is_placeholder=True).count(),
        },
    )


def tech_detail(request, slug):
    item = get_object_or_404(TechItem, slug=slug)
    requirements = Requirement.objects.filter(item=item).select_related("requires").order_by("requires__name")
    unlocks = Requirement.objects.filter(requires=item).select_related("item").order_by("item__name")
    # the same edge may be reported by two pages -> show it once
    requirements = list({r.requires_id: r for r in requirements}.values())
    unlocks = list({r.item_id: r for r in unlocks}.values())
    is_owned = OwnedTech.objects.filter(user=request.user, item=item).exists()
    return render(
        request,
        "techtree/tech_detail.html",
        {
            "item": item,
            "costs": item.costs.select_related("resource"),
            "requirements": requirements,
            "unlocks": unlocks,
            "ancestor_count": len(ancestors(item)),
            "revisions": item.revisions.select_related("paste__submitted_by")[:20],
            "is_owned": is_owned,
        },
    )


@submit_required
@require_POST
def toggle_owned(request, slug):
    item = get_object_or_404(TechItem, slug=slug)
    owned, created = OwnedTech.objects.get_or_create(user=request.user, item=item)
    if not created:
        owned.delete()
    return render(request, "techtree/_owned_button.html", {"item": item, "is_owned": created})


def tech_graph(request):
    focus = None
    if request.GET.get("focus"):
        focus = get_object_or_404(TechItem, slug=request.GET["focus"])
    return render(request, "techtree/tech_graph.html", {"focus": focus})


def tech_graph_json(request):
    focus = None
    if request.GET.get("focus"):
        focus = get_object_or_404(TechItem, slug=request.GET["focus"])
    return JsonResponse(graph_json(focus))


def planner(request):
    targets = TechItem.objects.filter(is_placeholder=False).order_by("kind", "name")
    target = None
    plan = None
    slug = request.GET.get("ziel")
    if slug:
        target = get_object_or_404(TechItem, slug=slug)
        owned = set(OwnedTech.objects.filter(user=request.user).values_list("item_id", flat=True))
        if request.GET.get("alles"):
            owned = set()
        plan = plan_for(target, owned)
    return render(request, "techtree/planner.html", {"targets": targets, "target": target, "plan": plan})
