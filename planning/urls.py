from django.urls import path

from . import team_views, views

urlpatterns = [
    path("", views.plan_list, name="plan_list"),
    path("hinzufuegen/", views.plan_quick_add, name="plan_quick_add"),
    path("mitglieder/", views.member_plans, name="member_plans"),
    path("<int:pk>/", views.plan_detail, name="plan_detail"),
    path("<int:pk>/bearbeiten/", views.plan_edit, name="plan_edit"),
    path("<int:pk>/aktivieren/", views.plan_activate, name="plan_activate"),
    path("<int:pk>/kopieren/", views.plan_copy, name="plan_copy"),
    path("<int:pk>/vorlage/", views.plan_share, name="plan_share"),
    path("<int:pk>/loeschen/", views.plan_delete, name="plan_delete"),
    path("<int:pk>/ziel/", views.goal_add, name="goal_add"),
    path("<int:pk>/reihenfolge/", views.goal_order, name="goal_order"),
    path("ziel/<int:pk>/bearbeiten/", views.goal_edit, name="goal_edit"),
    path("ziel/<int:pk>/verschieben/", views.goal_move, name="goal_move"),
    path("ziel/<int:pk>/abhaken/", views.goal_done, name="goal_done"),
    path("ziel/<int:pk>/loeschen/", views.goal_delete, name="goal_delete"),
    path("team/", team_views.team_goals, name="team_goals"),
    path("team/neu/", team_views.team_goal_create, name="team_goal_create"),
    path("team/bedarf/", team_views.team_need_view, name="team_need"),
    path("team/<int:pk>/", team_views.team_goal_detail, name="team_goal_detail"),
    path("team/<int:pk>/bearbeiten/", team_views.team_goal_edit, name="team_goal_edit"),
    path("team/<int:pk>/abschliessen/", team_views.team_goal_close, name="team_goal_close"),
    path("team/<int:pk>/loeschen/", team_views.team_goal_delete, name="team_goal_delete"),
    path("team/<int:pk>/beitragen/", team_views.team_goal_contribute, name="team_goal_contribute"),
    path("team/teil/<int:pk>/einteilen/", team_views.team_part_assign, name="team_part_assign"),
    path("team/teil/<int:pk>/abhaken/", team_views.team_part_done, name="team_part_done"),
]
