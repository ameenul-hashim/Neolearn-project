from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .models import ClassroomSession, ClassroomParticipant
from .permissions import (
    get_active_teacher,
    is_authorized_admin,
)
from .services import (
    create_classroom,
    activate_classroom,
    leave_classroom,
    end_classroom,
    admit_student_to_classroom,
    create_livekit_participant_token,
    ClassroomPermissionError,
    ClassroomStateError,
    ClassroomValidationError,
)


# ============================================================
# SESSION ACCESS HELPERS
# ============================================================

def _session_payload(session):
    """Convert a classroom session into JSON-safe data."""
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


def _is_host_account(user):
    return (
        is_authorized_admin(user)
        or get_active_teacher(user) is not None
    )


def _host_accessible_sessions_for_user(user):
    """
    Admins can inspect all sessions.
    Active teachers can inspect standalone sessions they created and
    scheduled sessions assigned to their teacher profile.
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


def _accessible_sessions_for_user(user):
    """
    Return sessions visible to this user.

    Hosts use their host-level access rules. Other users can see only
    sessions for which they already have a participant record.
    """
    if _is_host_account(user):
        return _host_accessible_sessions_for_user(user)

    participant_session_ids = ClassroomParticipant.objects.filter(
        user=user
    ).values_list("session_id", flat=True)

    return ClassroomSession.objects.filter(
        pk__in=participant_session_ids
    )


def _get_accessible_session(user, session_id):
    """Fetch a session only when the user has access to inspect it."""
    queryset = _accessible_sessions_for_user(user)

    return get_object_or_404(
        queryset.select_related(
            "created_by",
            "live_class",
            "live_class__teacher",
            "live_class__batch",
        ),
        pk=session_id,
    )


def _get_host_accessible_session(user, session_id):
    """Fetch a session using host permissions only."""
    return get_object_or_404(
        _host_accessible_sessions_for_user(user).select_related(
            "created_by",
            "live_class",
            "live_class__teacher",
            "live_class__batch",
        ),
        pk=session_id,
    )


def _service_error_response(error):
    """Translate known service exceptions into consistent JSON responses."""
    if isinstance(error, ClassroomPermissionError):
        return JsonResponse(
            {"success": False, "error": str(error)},
            status=403,
        )

    if isinstance(error, ClassroomStateError):
        return JsonResponse(
            {"success": False, "error": str(error)},
            status=409,
        )

    if isinstance(error, ClassroomValidationError):
        return JsonResponse(
            {"success": False, "error": str(error)},
            status=400,
        )

    raise error


# ============================================================
# TEACHER STUDIO
# ============================================================

@login_required
@require_GET
def teacher_studio_view(request, session_id):
    """
    Render the existing Teacher Studio for the assigned teacher.

    The scheduled Start Class workflow remains responsible for creating
    and activating the session. The browser obtains its LiveKit token
    through classroom_join_view after this page loads.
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


# ============================================================
# CLASSROOM LIST / CREATE / DETAIL
# ============================================================

@login_required
@require_GET
def classroom_list_view(request):
    """List classroom sessions accessible to the current user."""
    sessions = _accessible_sessions_for_user(request.user)

    if not sessions.exists() and not _is_host_account(request.user):
        has_participant_record = ClassroomParticipant.objects.filter(
            user=request.user
        ).exists()

        if not has_participant_record:
            return JsonResponse(
                {
                    "success": False,
                    "error": "You are not authorized to access classrooms.",
                },
                status=403,
            )

    sessions = sessions.select_related(
        "created_by",
        "live_class",
        "live_class__teacher",
        "live_class__batch",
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

    Scheduled classes must continue to use the existing scheduled-class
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
    """Return a session only if the current user has access to it."""
    session = _get_accessible_session(request.user, session_id)

    return JsonResponse(
        {
            "success": True,
            "classroom": _session_payload(session),
        }
    )


# ============================================================
# ACTIVATE CLASSROOM
# ============================================================

@login_required
@require_POST
def classroom_activate_view(request, session_id):
    """Activate a standalone classroom through the service layer."""
    session = _get_host_accessible_session(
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


# ============================================================
# JOIN CLASSROOM AND OBTAIN LIVEKIT TOKEN
# ============================================================

@login_required
@require_POST
def classroom_join_view(request, session_id):
    """
    Register the current user as a participant and return LiveKit details.

    Students must pass the exact-batch active-purchase check in
    admit_student_to_classroom(). Admins and teachers must already have
    been registered as hosts by the authorized classroom start/activation
    flow. No user receives a token merely by knowing a session ID.
    """
    session = get_object_or_404(
        ClassroomSession.objects.select_related(
            "live_class",
            "live_class__teacher",
            "live_class__batch",
        ),
        pk=session_id,
    )

    try:
        if _is_host_account(request.user):
            # Verify this host is authorized for this particular session.
            session = _get_host_accessible_session(
                request.user,
                session_id,
            )

            participant = get_object_or_404(
                ClassroomParticipant,
                session=session,
                user=request.user,
            )

            # A host's participant role must match their account authority.
            if is_authorized_admin(request.user):
                expected_role = ClassroomParticipant.Role.ADMIN
            else:
                expected_role = ClassroomParticipant.Role.TEACHER

            if participant.role != expected_role:
                raise ClassroomPermissionError(
                    "Your classroom participant role is not authorized."
                )
        else:
            # This performs the active purchase check for the exact batch.
            participant = admit_student_to_classroom(
                user=request.user,
                session=session,
            )

        livekit_details = create_livekit_participant_token(
            user=request.user,
            session=session,
            participant=participant,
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
            "message": "You are authorized to join this classroom.",
            "classroom": _session_payload(session),
            "participant": {
                "id": participant.pk,
                "role": participant.role,
                "status": participant.status,
            },
            "livekit": livekit_details,
        }
    )


# ============================================================
# LEAVE CLASSROOM
# ============================================================

@login_required
@require_POST
def classroom_leave_view(request, session_id):
    """
    Record that the current user has left the classroom.

    Leaving does not end the classroom session. Students can leave their
    own participant session; hosts must have host-level access.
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


# ============================================================
# END CLASSROOM
# ============================================================

@login_required
@require_POST
def classroom_end_view(request, session_id):
    """
    End the entire classroom session.

    The service layer remains responsible for checking who can end it.
    """
    session = _get_host_accessible_session(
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