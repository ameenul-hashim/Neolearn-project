
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .models import ClassroomSession
from .permissions import (
    get_active_teacher,
    is_authorized_admin,
)
from .services import (
    create_classroom,
    activate_classroom,
    leave_classroom,
    end_classroom,
    ClassroomPermissionError,
    ClassroomStateError,
    ClassroomValidationError,
)


def _session_payload(session):
    """
    Convert a classroom session into JSON-safe data.

    Keep the existing response fields stable so the current
    frontend/API consumers continue to work.
    """

    return {
        "id": session.id,
        "session_uuid": str(session.session_uuid),
        "title": session.title,
        "description": session.description,
        "status": session.status,
        "created_at": (
            session.created_at.isoformat()
            if session.created_at else None
        ),
        "activated_at": (
            session.activated_at.isoformat()
            if session.activated_at else None
        ),
        "ended_at": (
            session.ended_at.isoformat()
            if session.ended_at else None
        ),
    }


def _accessible_sessions_for_user(user):
    """
    Return only sessions the current user is allowed to inspect.

    Admins:
        Can inspect all classroom sessions.

    Active teachers:
        Can inspect standalone sessions they created and
        scheduled-class sessions assigned to their teacher profile.

    Students:
        Are not granted access here yet.
    """

    if is_authorized_admin(user):
        return ClassroomSession.objects.all()

    teacher = get_active_teacher(user)

    if teacher is None:
        return ClassroomSession.objects.none()

    return ClassroomSession.objects.filter(
        Q(created_by=user)
        | Q(live_class__teacher=teacher)
    )


def _get_accessible_session(user, session_id):
    """
    Fetch a session only when the user has classroom-level access.
    """

    queryset = _accessible_sessions_for_user(user)

    return get_object_or_404(
        queryset.select_related(
            "created_by",
            "live_class",
            "live_class__teacher",
        ),
        pk=session_id,
    )


@login_required
@require_GET
def teacher_studio_view(request, session_id):
    """
    Render the existing Teacher Studio for the assigned teacher
    of an active scheduled live class.

    This page does not create or activate a classroom.
    The existing Start Class workflow remains responsible for that.
    """

    teacher = get_active_teacher(request.user)

    if teacher is None:
        return get_object_or_404(
            ClassroomSession.objects.none(),
            pk=session_id,
        )

    session = get_object_or_404(
        ClassroomSession.objects.select_related(
            "live_class",
            "live_class__teacher",
            "live_class__batch",
            "live_class__subject",
            "live_class__chapter",
        ),
        pk=session_id,
        live_class__isnull=False,
        live_class__teacher=teacher,
        status=ClassroomSession.Status.LIVE,
    )

    return render(
        request,
        "teachers/live_classroom/teacher_studio.html",
        {
            "live_class": session.live_class,
            "classroom_session": session,
        },
    )


def _service_error_response(error):
    """
    Translate known service-layer exceptions into consistent
    JSON HTTP responses.
    """

    if isinstance(error, ClassroomPermissionError):
        return JsonResponse(
            {
                "success": False,
                "error": str(error),
            },
            status=403,
        )

    if isinstance(error, ClassroomStateError):
        return JsonResponse(
            {
                "success": False,
                "error": str(error),
            },
            status=409,
        )

    if isinstance(error, ClassroomValidationError):
        return JsonResponse(
            {
                "success": False,
                "error": str(error),
            },
            status=400,
        )

    raise error


@login_required
@require_GET
def classroom_list_view(request):
    """
    List classroom sessions accessible to the current user.
    """

    sessions = _accessible_sessions_for_user(request.user)

    if not sessions.exists():
        if not (
            is_authorized_admin(request.user)
            or get_active_teacher(request.user) is not None
        ):
            return JsonResponse(
                {
                    "success": False,
                    "error": (
                        "You are not authorized to access classrooms."
                    ),
                },
                status=403,
            )

    sessions = sessions.select_related(
        "created_by",
        "live_class",
        "live_class__teacher",
    ).order_by("-created_at")

    return JsonResponse(
        {
            "success": True,
            "sessions": [
                _session_payload(session)
                for session in sessions
            ],
        }
    )


@login_required
@require_POST
def classroom_create_view(request):
    """
    Create a standalone development classroom.

    Scheduled classes must use the existing scheduled-class
    Start Class workflow.
    """

    try:
        session = create_classroom(
            user=request.user,
            title=request.POST.get("title", ""),
            description=request.POST.get("description", ""),
        )
    except (
        ClassroomPermissionError,
        ClassroomStateError,
        ClassroomValidationError,
    ) as error:
        return _service_error_response(error)

    return JsonResponse(
        {
            "success": True,
            "message": "Classroom created successfully.",
            "classroom": _session_payload(session),
        },
        status=201,
    )


@login_required
@require_GET
def classroom_detail_view(request, session_id):
    """
    Return one classroom session if the current user can access it.
    """

    session = _get_accessible_session(
        request.user,
        session_id,
    )

    return JsonResponse(
        {
            "success": True,
            "classroom": _session_payload(session),
        }
    )


@login_required
@require_POST
def classroom_activate_view(request, session_id):
    """
    Activate a classroom through the existing service layer.
    """

    session = _get_accessible_session(
        request.user,
        session_id,
    )

    try:
        session = activate_classroom(
            user=request.user,
            session=session,
        )
    except (
        ClassroomPermissionError,
        ClassroomStateError,
        ClassroomValidationError,
    ) as error:
        return _service_error_response(error)

    return JsonResponse(
        {
            "success": True,
            "message": "Classroom activated successfully.",
            "classroom": _session_payload(session),
        }
    )


@login_required
@require_POST
def classroom_leave_view(request, session_id):
    """
    Record that the current user has left the classroom.

    Leaving does not end the classroom session.
    """

    session = _get_accessible_session(
        request.user,
        session_id,
    )

    try:
        participant = leave_classroom(
            user=request.user,
            session=session,
        )
    except (
        ClassroomPermissionError,
        ClassroomStateError,
        ClassroomValidationError,
    ) as error:
        return _service_error_response(error)

    return JsonResponse(
        {
            "success": True,
            "message": (
                "You left the classroom. The session remains active."
            ),
            "participant_status": participant.status,
        }
    )


@login_required
@require_POST
def classroom_end_view(request, session_id):
    """
    End the entire classroom session.

    Existing service-layer permissions remain responsible
    for authorizing this operation.
    """

    session = _get_accessible_session(
        request.user,
        session_id,
    )

    reason = request.POST.get("reason", "")

    try:
        session = end_classroom(
            user=request.user,
            session=session,
            reason=reason,
        )
    except (
        ClassroomPermissionError,
        ClassroomStateError,
        ClassroomValidationError,
    ) as error:
        return _service_error_response(error)

    return JsonResponse(
        {
            "success": True,
            "message": "The entire classroom has ended.",
            "classroom": _session_payload(session),
        }
    )
