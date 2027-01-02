from django.contrib import admin

from .models import BuildPlan, Milestone, PlanGoal, TeamAssignment, TeamGoal, TeamPart


class PlanGoalInline(admin.TabularInline):
    model = PlanGoal
    extra = 0
    raw_id_fields = ["item", "milestone"]


class MilestoneInline(admin.TabularInline):
    model = Milestone
    extra = 0


@admin.register(BuildPlan)
class BuildPlanAdmin(admin.ModelAdmin):
    list_display = ["name", "user", "is_active", "is_template", "from_scratch", "updated_at"]
    search_fields = ["name", "user__username"]
    raw_id_fields = ["user"]
    inlines = [MilestoneInline, PlanGoalInline]


class TeamPartInline(admin.TabularInline):
    model = TeamPart
    extra = 0
    raw_id_fields = ["item", "created_by"]


@admin.register(TeamGoal)
class TeamGoalAdmin(admin.ModelAdmin):
    list_display = ["title", "due", "created_by", "closed_at"]
    search_fields = ["title"]
    raw_id_fields = ["created_by"]
    inlines = [TeamPartInline]


class TeamAssignmentInline(admin.TabularInline):
    model = TeamAssignment
    extra = 0
    raw_id_fields = ["user"]


@admin.register(TeamPart)
class TeamPartAdmin(admin.ModelAdmin):
    list_display = ["goal", "item", "amount", "mode", "wanted"]
    raw_id_fields = ["goal", "item", "created_by"]
    inlines = [TeamAssignmentInline]
