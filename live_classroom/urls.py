
from django.urls import path
from . import views

app_name = "live_classroom"

urlpatterns = [
    path(
        "",
        views.classroom_list_view,
        name="classroom_list",
    ),

    path(
        "create/",
        views.classroom_create_view,
        name="classroom_create",
    ),

    # Teacher Studio — scheduled live classroom
    path(
        "teacher/<int:session_id>/studio/",
        views.teacher_studio_view,
        name="teacher_studio",
    ),

    path(
        "<int:session_id>/",
        views.classroom_detail_view,
        name="classroom_detail",
    ),

    path(
        "<int:session_id>/activate/",
        views.classroom_activate_view,
        name="classroom_activate",
    ),

    path(
        "<int:session_id>/leave/",
        views.classroom_leave_view,
        name="classroom_leave",
    ),

    path(
        "<int:session_id>/end/",
        views.classroom_end_view,
        name="classroom_end",
    ),
    path(
    "<int:session_id>/join/",
    views.classroom_join_view,
    name="classroom_join",
    ),
]
