from django import forms
from django.db import transaction

from ingest.parsers.util import parse_coords
from techtree.models import TechItem

from .catalog import has_levels
from .models import BuildPlan, Milestone, PlanGoal, TeamGoal, TeamPart

MAX_AMOUNT = 100_000
MAX_LEVEL = 50  # for a building whose highest level is not known
MAX_PARTS = 20  # parts of a team goal


class PlanForm(forms.ModelForm):
    class Meta:
        model = BuildPlan
        fields = ["name", "from_scratch"]
        labels = {"from_scratch": "Neustart: ab null planen, ohne meine vorhandenen Gebäude, Forschungen und Vorräte"}
        help_texts = {"from_scratch": ""}
        widgets = {"name": forms.TextInput(attrs={"placeholder": "z. B. Weg zur großen Werft"})}


def check_amount(form: forms.Form, item: TechItem | None, data: dict) -> None:
    """Research is done once; otherwise the amount has to be possible."""
    amount = data.get("amount")
    if item is None or amount is None:
        return
    if item.kind == TechItem.Kind.RESEARCH:
        data["amount"] = 1
        return
    if amount < 1 or amount > MAX_AMOUNT:
        form.add_error("amount", f"Bitte eine Zahl von 1 bis {MAX_AMOUNT} angeben.")
    highest = (item.attributes or {}).get("max_level")
    if has_levels(item) and amount > (highest or MAX_LEVEL):
        known = f"{item.name} hat höchstens Stufe {highest}."
        form.add_error("amount", known if highest else f"Bitte eine Stufe von 1 bis {MAX_LEVEL} angeben.")


def item_field(label: str = "Ziel") -> forms.ModelChoiceField:
    return forms.ModelChoiceField(
        TechItem.objects.filter(is_placeholder=False),
        to_field_name="slug",
        label=label,
        error_messages={"required": "Bitte ein Ziel wählen.", "invalid_choice": "Dieses Ziel gibt es nicht."},
    )


class GoalForm(forms.ModelForm):
    """Amount and planet of a goal; the item of an existing goal stays."""

    class Meta:
        model = PlanGoal
        fields = ["amount", "planet"]
        widgets = {
            "amount": forms.NumberInput(attrs={"min": 1, "max": MAX_AMOUNT}),
            "planet": forms.TextInput(attrs={"placeholder": "egal, oder z. B. 3:42:3", "list": "eigene-planeten"}),
        }

    def target_item(self) -> TechItem | None:
        return self.instance.item

    def clean_planet(self):
        planet = self.cleaned_data["planet"].strip()
        coords = parse_coords(planet) if planet else None
        return ":".join(map(str, coords)) if coords else planet

    def clean(self):
        data = super().clean()
        item = self.target_item()
        check_amount(self, item, data)
        if item is not None and item.kind == TechItem.Kind.RESEARCH:
            data["planet"] = ""  # counts for all planets
        return data


class NewGoalForm(GoalForm):
    item = item_field()

    class Meta(GoalForm.Meta):
        fields = ["item", "amount", "planet"]

    def target_item(self):
        return self.cleaned_data.get("item")


class MilestoneChoice(forms.ModelMultipleChoiceField):
    """The goals of a plan, with their planet and the other milestone they belong to."""

    milestone = None

    def label_from_instance(self, goal):
        label = f"{goal.title} auf {goal.planet}" if goal.planet else goal.title
        if goal.milestone_id and goal.milestone_id != self.milestone:
            label += f" (bisher: {goal.milestone.name})"
        return label


class MilestoneForm(forms.ModelForm):
    """A milestone with its goals. A goal belongs to one milestone at most, so it moves here."""

    goals = MilestoneChoice(
        PlanGoal.objects.none(),
        label="Welche Ziele gehören dazu?",
        widget=forms.CheckboxSelectMultiple,
        help_text="Nur das, was du dafür am Ende haben willst. Voraussetzungen rechnet iudb selbst dazu.",
        error_messages={"required": "Bitte mindestens ein Ziel wählen."},
    )

    class Meta:
        model = Milestone
        fields = ["name", "due"]
        labels = {"due": "Bis wann? (freiwillig)"}
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "z. B. Erste Kolonie"}),
            "due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["goals"].milestone = self.instance.pk
        self.fields["goals"].queryset = self.instance.plan.goals.select_related("item", "milestone")
        if self.instance.pk:
            self.initial["goals"] = list(self.instance.goals.values_list("pk", flat=True))

    def save(self, commit=True):
        chosen = [goal.pk for goal in self.cleaned_data["goals"]]
        with transaction.atomic():
            milestone = super().save(commit)
            milestone.goals.exclude(pk__in=chosen).update(milestone=None)
            PlanGoal.objects.filter(plan=milestone.plan_id, pk__in=chosen).update(milestone=milestone)
            milestone.plan.save(update_fields=["updated_at"])
        return milestone


class TeamGoalForm(forms.ModelForm):
    """What a team goal is about; its parts come from ``PartFormSet``."""

    class Meta:
        model = TeamGoal
        fields = ["title", "due", "note"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "z. B. Erste Kolonien"}),
            "due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "note": forms.Textarea(attrs={"rows": 2, "placeholder": "Wozu? Was soll danach möglich sein?"}),
        }


class PartForm(forms.ModelForm):
    """One part of a team goal. The item of an existing part stays, because members took it on."""

    item = item_field("Was")

    class Meta:
        model = TeamPart
        fields = ["mode", "wanted", "amount", "item"]
        widgets = {
            "amount": forms.NumberInput(attrs={"min": 1, "max": MAX_AMOUNT}),
            "wanted": forms.NumberInput(attrs={"min": 1, "max": 1000}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["wanted"].error_messages["min_value"] = "Bitte mindestens 1 Mitglied angeben."
        if self.instance.pk:
            del self.fields["item"]

    def clean_wanted(self):
        wanted = self.cleaned_data["wanted"]
        if wanted is not None and not 1 <= wanted <= 1000:
            raise forms.ValidationError("Bitte mindestens 1 Mitglied angeben.")
        return wanted

    def clean(self):
        data = super().clean()
        item = self.instance.item if self.instance.pk else data.get("item")
        check_amount(self, item, data)
        mode = data.get("mode")
        if mode != TeamPart.Mode.SOME:
            data["wanted"] = None
        elif "wanted" not in self.errors:
            data["wanted"] = data.get("wanted") or 1
        if mode == TeamPart.Mode.SUM and item is not None:
            if item.kind == TechItem.Kind.RESEARCH:
                self.add_error("mode", "Eine Forschung kann man nicht zusammenzählen. Nimm „Jeder“ oder „Einige“.")
            elif has_levels(item):
                self.add_error("mode", "Stufen kann man nicht zusammenzählen. Nimm „Jeder“ oder „Einige“.")
        return data


class BasePartFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        kept = [
            form
            for form in self.forms
            if (form.instance.pk or form.has_changed()) and not (form.cleaned_data or {}).get("DELETE")
        ]
        if not any(self.errors) and not kept:
            raise forms.ValidationError("Ein Teamziel braucht mindestens einen Teil.")


PartFormSet = forms.inlineformset_factory(
    TeamGoal,
    TeamPart,
    form=PartForm,
    formset=BasePartFormSet,
    extra=0,
    max_num=MAX_PARTS,
    validate_max=True,
    can_delete=True,
)
