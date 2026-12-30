from django.db import migrations


def goals_to_parts(apps, schema_editor):
    """Every team goal so far becomes a goal with one part, named after its item. Who took it on
    and what was ticked off stays."""
    TeamGoal = apps.get_model("planning", "TeamGoal")
    TeamPart = apps.get_model("planning", "TeamPart")
    TeamAssignment = apps.get_model("planning", "TeamAssignment")
    for goal in TeamGoal.objects.select_related("item"):
        part = TeamPart.objects.create(
            goal=goal,
            order=1,
            item=goal.item,
            amount=goal.amount,
            mode="each" if goal.wanted is None else "some",
            wanted=goal.wanted,
            created_by_id=goal.created_by_id,
        )
        name = goal.item.name if goal.amount == 1 else f"{goal.amount} × {goal.item.name}"
        TeamGoal.objects.filter(pk=goal.pk).update(title=name[:100])
        TeamAssignment.objects.filter(goal=goal).update(part=part)


def newest_plan_becomes_active(apps, schema_editor):
    """The plan a member changed last, but not a new start, which is only a thought."""
    BuildPlan = apps.get_model("planning", "BuildPlan")
    active = {}
    for pk, user_id in (
        BuildPlan.objects.filter(from_scratch=False).order_by("updated_at", "pk").values_list("pk", "user_id")
    ):
        active[user_id] = pk
    BuildPlan.objects.filter(pk__in=active.values()).update(is_active=True)


class Migration(migrations.Migration):

    dependencies = [
        ('planning', '0003_team_parts_and_active_plans'),
    ]

    operations = [
        migrations.RunPython(goals_to_parts, migrations.RunPython.noop),
        migrations.RunPython(newest_plan_becomes_active, migrations.RunPython.noop),
    ]
