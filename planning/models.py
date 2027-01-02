from django.conf import settings
from django.db import models, transaction
from django.urls import reverse

from .catalog import titled


class BuildPlanQuerySet(models.QuerySet):
    def active_of(self, user):
        """The plan the member follows right now, None without one."""
        return self.filter(user=user, is_active=True).order_by("pk").first()

    def active_or_new(self, user):
        """The active plan, or a first one for a member who has none."""
        return self.active_of(user) or self.create(user=user, name="Mein Plan", is_active=True)

    def activate_newest(self, user) -> None:
        """Another plan takes over when the active one is gone; a new start never does."""
        plan = self.filter(user=user, from_scratch=False).order_by("-updated_at", "-pk").first()
        if plan is not None and self.active_of(user) is None:
            plan.activate()


class BuildPlan(models.Model):
    """A member's ordered list of goals. Only the goals are stored; the steps, costs, progress and the
    schedule are computed from the tech tree and the member's newest data (``planning.evaluate``,
    ``planning.forecast``).

    A member may have several plans, e.g. to compare two ways. One of them is the active plan: the
    start page, the overview of the leaders and the team goals look at it."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="build_plans", verbose_name="Mitglied"
    )
    name = models.CharField("Name", max_length=100)
    from_scratch = models.BooleanField(
        "Neustart",
        default=False,
        help_text="Plant ab null: Vorhandenes, Vorräte und Staatsform zählen nicht.",
    )
    is_active = models.BooleanField(
        "Aktiver Plan", default=False, help_text="Nach ihm richten sich Startseite und Überblick; höchstens einer."
    )
    is_template = models.BooleanField(
        "Vorlage",
        default=False,
        help_text="Alle Mitglieder sehen die Ziele (ohne Planeten und Fortschritt) und können sie übernehmen.",
    )
    created_at = models.DateTimeField("Erstellt", auto_now_add=True)
    updated_at = models.DateTimeField("Geändert", auto_now=True)

    objects = BuildPlanQuerySet.as_manager()

    class Meta:
        verbose_name = "Ausbauplan"
        verbose_name_plural = "Ausbaupläne"
        ordering = ["user__username", "-is_active", "name", "pk"]

    def __str__(self):
        return f"{self.user}: {self.name}"

    def get_absolute_url(self):
        return reverse("plan_detail", args=[self.pk])

    def visible_to(self, user) -> bool:
        """With progress and planets: the owner, and admins, HP and HC."""
        return self.user_id == user.pk or user.can_manage_members

    def activate(self) -> None:
        """Make this the member's active plan and no other."""
        with transaction.atomic():
            BuildPlan.objects.filter(user=self.user_id, is_active=True).exclude(pk=self.pk).update(is_active=False)
            self.is_active = True
            self.save(update_fields=["is_active"])

    def add(self, item, amount=1, planet="", first=False) -> "PlanGoal":
        """A new goal at the end, or in front of all others."""
        with transaction.atomic():
            orders = [goal.order for goal in self.goals.select_for_update()]
            if first:
                self.goals.update(order=models.F("order") + 1)
            order = min(orders, default=1) if first else max(orders, default=0) + 1
            goal = PlanGoal.objects.create(plan=self, item=item, amount=amount, planet=planet, order=order)
            self.save(update_fields=["updated_at"])
        return goal

    def sort(self, goals: list["PlanGoal"]) -> None:
        """Store the goals in this order."""
        for order, goal in enumerate(goals, start=1):
            goal.order = order
        PlanGoal.objects.bulk_update(goals, ["order"])
        self.save(update_fields=["updated_at"])

    def copy_for(self, user) -> "BuildPlan":
        """The same goals as a new plan. Planets and milestones are only copied for the owner, ticks never."""
        own = user.pk == self.user_id
        with transaction.atomic():
            name = f"Kopie von {self.name}"[:100] if own else self.name
            plan = BuildPlan.objects.create(user=user, name=name, from_scratch=self.from_scratch)
            goals = [
                PlanGoal(plan=plan, order=order, item_id=goal.item_id, amount=goal.amount)
                for order, goal in enumerate(self.goals.all(), start=1)
            ]
            if own:
                milestones = {
                    old.pk: Milestone.objects.create(plan=plan, name=old.name, due=old.due, order=old.order)
                    for old in self.milestones.all()
                }
                for copy, goal in zip(goals, self.goals.all(), strict=True):
                    copy.planet = goal.planet
                    copy.milestone = milestones.get(goal.milestone_id)
            PlanGoal.objects.bulk_create(goals)
        return plan


class Milestone(models.Model):
    """A big aim on the way through a plan, e.g. "Erste Kolonie": reached when all its goals are. The
    order of the milestones is their priority; the goals of the plan keep an order of their own."""

    plan = models.ForeignKey(BuildPlan, on_delete=models.CASCADE, related_name="milestones")
    order = models.PositiveIntegerField("Reihenfolge", default=0)
    name = models.CharField("Name", max_length=100)
    due = models.DateField("Bis", null=True, blank=True)

    class Meta:
        verbose_name = "Meilenstein"
        verbose_name_plural = "Meilensteine"
        ordering = ["order", "pk"]

    def __str__(self):
        return self.name


class PlanGoal(models.Model):
    """ "3 × kleine Eisenmine auf 3:42:3". ``amount`` is the wanted total, not what is added.

    A building with levels has one entry per level in the game, so there it is the wanted level."""

    plan = models.ForeignKey(BuildPlan, on_delete=models.CASCADE, related_name="goals")
    order = models.PositiveIntegerField("Reihenfolge", default=0)
    item = models.ForeignKey("techtree.TechItem", on_delete=models.CASCADE, related_name="+", verbose_name="Ziel")
    amount = models.PositiveIntegerField("Anzahl oder Stufe", default=1)
    planet = models.CharField(
        "Planet", max_length=100, blank=True, help_text="Koordinaten oder ein eigener Name; leer: egal wo."
    )
    done_at = models.DateTimeField("Von Hand abgehakt", null=True, blank=True)
    milestone = models.ForeignKey(
        Milestone, on_delete=models.SET_NULL, null=True, blank=True, related_name="goals", verbose_name="Meilenstein"
    )

    class Meta:
        verbose_name = "Ziel"
        verbose_name_plural = "Ziele"
        ordering = ["order", "pk"]

    def __str__(self):
        return self.title

    @property
    def title(self) -> str:
        return titled(self.item, self.amount)


class TeamGoalQuerySet(models.QuerySet):
    def open(self):
        return self.filter(closed_at__isnull=True)


class TeamGoal(models.Model):
    """Something the alliance wants to reach together, e.g. "Erste Kolonien". It consists of parts
    (``TeamPart``), each of them a goal for every member, for some, or for all together."""

    title = models.CharField("Titel", max_length=100)
    note = models.TextField("Beschreibung", max_length=1000, blank=True)
    due = models.DateField("Bis", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField("Erstellt", auto_now_add=True)
    closed_at = models.DateTimeField("Abgeschlossen", null=True, blank=True)

    objects = TeamGoalQuerySet.as_manager()

    class Meta:
        verbose_name = "Teamziel"
        verbose_name_plural = "Teamziele"
        ordering = [models.F("due").asc(nulls_last=True), "pk"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("team_goal_detail", args=[self.pk])


class TeamPart(models.Model):
    """One part of a team goal: ``amount`` × ``item`` for whom."""

    class Mode(models.TextChoices):
        EACH = "each", "Jeder"
        SOME = "some", "Einige"
        SUM = "sum", "Alle zusammen"

    goal = models.ForeignKey(TeamGoal, on_delete=models.CASCADE, related_name="parts")
    order = models.PositiveIntegerField("Reihenfolge", default=0)
    item = models.ForeignKey("techtree.TechItem", on_delete=models.CASCADE, related_name="+", verbose_name="Was")
    amount = models.PositiveIntegerField("Anzahl oder Stufe", default=1)
    mode = models.CharField("Für wen", max_length=4, choices=Mode.choices, default=Mode.EACH)
    wanted = models.PositiveSmallIntegerField(
        "Wie viele Mitglieder", null=True, blank=True, help_text="Nur bei „Einige“."
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = "Teil eines Teamziels"
        verbose_name_plural = "Teile der Teamziele"
        ordering = ["order", "pk"]

    def __str__(self):
        return self.title

    @property
    def title(self) -> str:
        return titled(self.item, self.amount)

    @property
    def for_everyone(self) -> bool:
        return self.mode == self.Mode.EACH

    @property
    def together(self) -> bool:
        return self.mode == self.Mode.SUM


class TeamAssignment(models.Model):
    """A member who takes on a part of a team goal. For a part of all members it only carries the
    tick; for one they reach together also how many the member wants to have in the end."""

    part = models.ForeignKey(TeamPart, on_delete=models.CASCADE, related_name="assignments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="team_assignments")
    amount = models.PositiveIntegerField("Zugesagt", null=True, blank=True, help_text="Nur bei „Alle zusammen“.")
    done_at = models.DateTimeField("Von Hand abgehakt", null=True, blank=True)

    class Meta:
        verbose_name = "Zuteilung"
        verbose_name_plural = "Zuteilungen"
        ordering = ["user__username"]
        constraints = [models.UniqueConstraint(fields=["part", "user"], name="teamassignment_part_unique")]

    def __str__(self):
        return f"{self.user}: {self.part}"
