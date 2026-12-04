from django.core.exceptions import ValidationError
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from live_classes.models import LiveClass, LiveClassStatus

from .models import (
    ClassroomSession,
    ClassroomParticipant,
    ClassroomAction,
)
from .permissions import (
    is_active_user,
    is_authorized_admin,
    is_authorized_teacher,
    get_active_teacher,
    can_create_classroom,
    can_activate_session,
    can_end_session,
    can_manage_participants,
    can_control_student_chat,
)


# ============================================================
# SERVICE EXCEPTIONS
# ============================================================

class ClassroomPermissionError(Exception):
    """Raised when a user is not authorized for an operation."""
    pass


class ClassroomStateError(Exception):
    """Raised when an operation is invalid for the current state."""
    pass


class ClassroomValidationError(Exception):
    """Raised when supplied classroom data is invalid."""
    pass


# ============================================================
# INTERNAL HELPERS
# ============================================================

def _validate_user(user):
    if not is_active_user(user):
        raise ClassroomPermissionError(
            "An active authenticated account is required."
        )


def _validate_reason(reason, max_length=5000):
    reason = (reason or "").strip()

    if len(reason) > max_length:
        raise ClassroomValidationError(
            f"Reason cannot exceed {max_length} characters."
        )

    return reason


def _get_host_role(user):
    if is_authorized_admin(user):
        return ClassroomParticipant.Role.ADMIN

    if is_authorized_teacher(user):
        return ClassroomParticipant.Role.TEACHER

    raise ClassroomPermissionError(
        "Only an authorized admin or active teacher can host a classroom."
    )


def _record_action(
    session,
    performed_by,
    action_type,
    participant=None,
    reason="",
    metadata=None,
):
    return ClassroomAction.objects.create(
        session=session,
        participant=participant,
        performed_by=performed_by,
        action_type=action_type,
        reason=reason or "",
        metadata=metadata or {},
    )


# ============================================================
# CREATE CLASSROOM
# ============================================================

@transaction.atomic
def create_classroom(user, title, description=""):
    """
    Create a NeoLearner classroom session.

    This currently supports standalone development
    classrooms. Scheduled LiveClass integration will
    be connected through the Teacher Join Now flow.
    """

    _validate_user(user)

    if not can_create_classroom(user):
        raise ClassroomPermissionError(
            "You are not authorized to create a classroom."
        )

    title = (title or "").strip()
    description = (description or "").strip()

    if not title:
        raise ClassroomValidationError(
            "Classroom title is required."
        )

    if len(title) > 200:
        raise ClassroomValidationError(
            "Classroom title cannot exceed 200 characters."
        )

    session = ClassroomSession(
        title=title,
        description=description,
        created_by=user,
        status=ClassroomSession.Status.CREATED,
    )

    try:
        session.full_clean()
    except ValidationError as error:
        raise ClassroomValidationError(str(error))

    session.save()

    return session


# ============================================================
# ACTIVATE CLASSROOM
# ============================================================

@transaction.atomic
def activate_classroom(user, session):
    """
    Activate a previously created classroom.

    Creates or updates the host's participant record.
    This does not create a real LiveKit room or start
    audio/video streaming.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if not can_activate_session(user, session):
        raise ClassroomPermissionError(
            "You are not authorized to activate this classroom."
        )

    if session.status != ClassroomSession.Status.CREATED:
        raise ClassroomStateError(
            "Only a created classroom can be activated."
        )

    now = timezone.now()
    host_role = _get_host_role(user)

    session.status = ClassroomSession.Status.LIVE
    session.activated_by = user
    session.activated_by_role = (
        ClassroomSession.HostRole.ADMIN
        if host_role == ClassroomParticipant.Role.ADMIN
        else ClassroomSession.HostRole.TEACHER
    )
    session.activated_at = now
    session.save(
        update_fields=[
            "status",
            "activated_by",
            "activated_by_role",
            "activated_at",
            "updated_at",
        ]
    )

    participant, created = (
        ClassroomParticipant.objects.get_or_create(
            session=session,
            user=user,
            defaults={
                "role": host_role,
                "status": ClassroomParticipant.Status.JOINED,
                "connection_state": (
                    ClassroomParticipant.ConnectionState.CONNECTED
                ),
                "first_joined_at": now,
                "last_joined_at": now,
                "last_seen_at": now,
            },
        )
    )

    if not created:
        if participant.is_blocked:
            raise ClassroomPermissionError(
                "This participant is blocked from the classroom."
            )

        participant.role = host_role
        participant.status = ClassroomParticipant.Status.JOINED
        participant.connection_state = (
            ClassroomParticipant.ConnectionState.CONNECTED
        )
        participant.last_joined_at = now
        participant.last_seen_at = now

        if participant.first_joined_at is None:
            participant.first_joined_at = now

        participant.save(
            update_fields=[
                "role",
                "status",
                "connection_state",
                "first_joined_at",
                "last_joined_at",
                "last_seen_at",
                "updated_at",
            ]
        )

    return session


# ============================================================
# START OR REUSE A SCHEDULED LIVE CLASSROOM
# ============================================================

def _get_scheduled_host_role(user, live_class):
    """
    Return the classroom role for an authorized host of this
    particular scheduled LiveClass.

    An Admin may host any scheduled class.
    A Teacher may host only a class assigned to their active,
    non-blocked Teacher profile.
    """

    if is_authorized_admin(user):
        return ClassroomParticipant.Role.ADMIN

    teacher = get_active_teacher(user)

    if teacher is not None and teacher.pk == live_class.teacher_id:
        return ClassroomParticipant.Role.TEACHER

    raise ClassroomPermissionError(
        "Only an authorized Admin or the assigned active Teacher "
        "can start this scheduled class."
    )


def _register_scheduled_host(session, user, host_role, now):
    """
    Create or refresh the authorized host's participant record.
    Existing blocks/removals are never silently overridden.
    """

    participant, created = ClassroomParticipant.objects.get_or_create(
        session=session,
        user=user,
        defaults={
            "role": host_role,
            "status": ClassroomParticipant.Status.JOINED,
            "connection_state": ClassroomParticipant.ConnectionState.CONNECTED,
            "first_joined_at": now,
            "last_joined_at": now,
            "last_seen_at": now,
        },
    )

    if not created:
        if participant.is_blocked or participant.status in (
            ClassroomParticipant.Status.BLOCKED,
            ClassroomParticipant.Status.REMOVED,
        ):
            raise ClassroomPermissionError(
                "This host participant is blocked or removed from the classroom."
            )

        was_already_joined = (
            participant.status == ClassroomParticipant.Status.JOINED
            and participant.connection_state
            == ClassroomParticipant.ConnectionState.CONNECTED
        )

        participant.role = host_role
        participant.status = ClassroomParticipant.Status.JOINED
        participant.connection_state = (
            ClassroomParticipant.ConnectionState.CONNECTED
        )

        if participant.first_joined_at is None:
            participant.first_joined_at = now

        if not was_already_joined:
            participant.last_joined_at = now

        participant.last_seen_at = now
        participant.save(
            update_fields=[
                "role",
                "status",
                "connection_state",
                "first_joined_at",
                "last_joined_at",
                "last_seen_at",
                "updated_at",
            ]
        )

    return participant


@transaction.atomic
def start_or_get_live_classroom(user, live_class):
    """
    Start the classroom attached to an existing scheduled LiveClass,
    or return its already-created LIVE session.

    Rules:
    - The LiveClass must be confirmed.
    - The existing five-minute early-start window is enforced.
    - The scheduled end time must not have passed.
    - Only an authorized Admin or the assigned active Teacher may start it.
    - A LiveClass can have only one ClassroomSession.
    - The first successful activation establishes the activation metadata.
    - A second authorized host reuses the same session and UUID.
    - Repeated calls do not reset the first activation timestamp.

    This operation updates NeoLearner's database state only. It does not
    create a real LiveKit room, issue provider tokens, start media streaming,
    or start a recording.
    """

    _validate_user(user)

    if live_class is None or not getattr(live_class, "pk", None):
        raise ClassroomValidationError(
            "A saved scheduled LiveClass is required."
        )

    # Lock the scheduled class row first. This serializes concurrent Admin
    # and Teacher start requests for the same LiveClass on PostgreSQL.
    try:
        scheduled_class = (
            LiveClass.objects
            .select_for_update()
            .select_related("batch", "subject", "chapter", "teacher")
            .get(pk=live_class.pk)
        )
    except LiveClass.DoesNotExist:
        raise ClassroomValidationError(
            "The requested scheduled live class was not found."
        )

    # Validate the host against this specific scheduled class.
    host_role = _get_scheduled_host_role(user, scheduled_class)

    now = timezone.now()

    if scheduled_class.status != LiveClassStatus.CONFIRMED:
        raise ClassroomStateError(
            "Only confirmed live classes can be started."
        )

    if scheduled_class.actual_end_at is not None:
        raise ClassroomStateError(
            "This live class has already ended."
        )

    if now < scheduled_class.start_at - timedelta(minutes=5):
        raise ClassroomStateError(
            "This class can only be started within five minutes "
            "of its scheduled start time."
        )

    if now >= scheduled_class.end_at:
        raise ClassroomStateError(
            "The scheduled class time has ended. Reschedule it before starting."
        )

    # The LiveClass row is locked, so another compliant start request for
    # this same class cannot create a second session concurrently.
    session = (
        ClassroomSession.objects
        .select_for_update()
        .filter(live_class=scheduled_class)
        .first()
    )

    if session is not None and session.status in (
        ClassroomSession.Status.ENDED,
        ClassroomSession.Status.FAILED,
    ):
        raise ClassroomStateError(
            "This classroom session has already ended or failed. "
            "It cannot be started again."
        )

    # Do not activate a session for a host who is already blocked/removed.
    if session is not None:
        existing_participant = (
            ClassroomParticipant.objects
            .select_for_update()
            .filter(session=session, user=user)
            .first()
        )

        if existing_participant is not None and (
            existing_participant.is_blocked
            or existing_participant.status in (
                ClassroomParticipant.Status.BLOCKED,
                ClassroomParticipant.Status.REMOVED,
            )
        ):
            raise ClassroomPermissionError(
                "You are blocked or removed from this classroom."
            )

    if session is None:
        # Recovery: if the legacy LiveClass timestamp was already set by the
        # old Start Class view, preserve it rather than replacing it.
        activation_time = scheduled_class.actual_start_at or now

        session = ClassroomSession(
            live_class=scheduled_class,
            title=str(scheduled_class)[:200],
            description=f"Scheduled live class {scheduled_class.slot_id}",
            status=ClassroomSession.Status.LIVE,
            created_by=user,
            activated_by=user,
            activated_by_role=(
                ClassroomSession.HostRole.ADMIN
                if host_role == ClassroomParticipant.Role.ADMIN
                else ClassroomSession.HostRole.TEACHER
            ),
            activated_at=activation_time,
        )

        try:
            session.full_clean()
        except ValidationError as error:
            raise ClassroomValidationError(str(error))

        session.save()

    elif session.status == ClassroomSession.Status.CREATED:
        # First activation of a previously-created scheduled session.
        activation_time = scheduled_class.actual_start_at or now

        session.status = ClassroomSession.Status.LIVE
        session.activated_by = user
        session.activated_by_role = (
            ClassroomSession.HostRole.ADMIN
            if host_role == ClassroomParticipant.Role.ADMIN
            else ClassroomSession.HostRole.TEACHER
        )
        session.activated_at = activation_time
        session.save(
            update_fields=[
                "status",
                "activated_by",
                "activated_by_role",
                "activated_at",
                "updated_at",
            ]
        )

    elif session.status == ClassroomSession.Status.LIVE:
        # A second authorized host is entering the already-live session.
        # Never replace the original activated_by / role / timestamp.
        activation_time = session.activated_at or scheduled_class.actual_start_at or now

        if session.activated_at is None:
            session.activated_at = activation_time
            session.save(
                update_fields=["activated_at", "updated_at"]
            )

    else:
        raise ClassroomStateError(
            "The classroom is not in a startable state."
        )

    # Keep the existing LiveClass actual-start timestamp aligned with the
    # first classroom activation. Never overwrite an existing timestamp.
    if scheduled_class.actual_start_at is None:
        scheduled_class.actual_start_at = activation_time
        scheduled_class.save(
            update_fields=["actual_start_at", "updated_at"]
        )

    _register_scheduled_host(
        session=session,
        user=user,
        host_role=host_role,
        now=now,
    )

    return session



# ============================================================
# LEAVE CLASSROOM
# ============================================================

@transaction.atomic
def leave_classroom(user, session):
    """
    Mark the current user as having left the classroom.

    Leaving does not end the whole classroom session.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "This classroom is not currently live."
        )

    participant = (
        ClassroomParticipant.objects
        .select_for_update()
        .filter(session=session, user=user)
        .first()
    )

    if participant is None:
        raise ClassroomPermissionError(
            "You are not a participant in this classroom."
        )

    if participant.is_blocked:
        raise ClassroomPermissionError(
            "You are blocked from this classroom."
        )

    if participant.status not in [
        ClassroomParticipant.Status.JOINED,
        ClassroomParticipant.Status.DISCONNECTED,
    ]:
        raise ClassroomStateError(
            "You are not currently joined to this classroom."
        )

    now = timezone.now()

    participant.status = ClassroomParticipant.Status.LEFT
    participant.connection_state = (
        ClassroomParticipant.ConnectionState.DISCONNECTED
    )
    participant.last_left_at = now
    participant.save(
        update_fields=[
            "status",
            "connection_state",
            "last_left_at",
            "updated_at",
        ]
    )

    return participant


# ============================================================
# RECONNECTING AND REJOINING
# ============================================================

@transaction.atomic
def mark_participant_reconnecting(user, session):
    """
    Mark a participant as temporarily disconnected.

    The classroom itself remains live.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "This classroom is not live."
        )

    participant = (
        ClassroomParticipant.objects
        .select_for_update()
        .filter(session=session, user=user)
        .first()
    )

    if participant is None or participant.is_blocked:
        raise ClassroomPermissionError(
            "You cannot reconnect to this classroom."
        )

    if participant.status not in [
        ClassroomParticipant.Status.JOINED,
        ClassroomParticipant.Status.DISCONNECTED,
    ]:
        raise ClassroomStateError(
            "This participant cannot reconnect from the current state."
        )

    participant.status = ClassroomParticipant.Status.DISCONNECTED
    participant.connection_state = (
        ClassroomParticipant.ConnectionState.RECONNECTING
    )
    participant.save(
        update_fields=[
            "status",
            "connection_state",
            "updated_at",
        ]
    )

    return participant


@transaction.atomic
def rejoin_classroom(user, session):
    """
    Rejoin an existing participant record.

    This does not authorize a new student who has
    no existing participant record.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "This classroom has ended or is not live."
        )

    participant = (
        ClassroomParticipant.objects
        .select_for_update()
        .filter(session=session, user=user)
        .first()
    )

    if participant is None:
        raise ClassroomPermissionError(
            "You do not have an existing classroom participation record."
        )

    if participant.is_blocked:
        raise ClassroomPermissionError(
            "You are blocked from this classroom."
        )

    if participant.status in [
        ClassroomParticipant.Status.REMOVED,
        ClassroomParticipant.Status.BLOCKED,
    ]:
        raise ClassroomPermissionError(
            "You are not allowed to rejoin this classroom."
        )

    now = timezone.now()

    participant.status = ClassroomParticipant.Status.JOINED
    participant.connection_state = (
        ClassroomParticipant.ConnectionState.CONNECTED
    )
    participant.last_joined_at = now
    participant.last_seen_at = now

    if participant.first_joined_at is None:
        participant.first_joined_at = now

    participant.save(
        update_fields=[
            "status",
            "connection_state",
            "first_joined_at",
            "last_joined_at",
            "last_seen_at",
            "updated_at",
        ]
    )

    return participant


# ============================================================
# END ENTIRE CLASSROOM
# ============================================================

@transaction.atomic
def end_classroom(user, session, reason=""):
    """
    End the entire classroom session.

    For a scheduled LiveClass, synchronize the existing LiveClass
    lifecycle fields so Admin/Teacher Live Now and completed-class
    views reflect the actual classroom end.

    This is different from an individual participant leaving.

    Lock order:
        1. Linked LiveClass, when this is a scheduled session.
        2. ClassroomSession.
    This matches the scheduled start service and avoids reversing
    the row-lock order during concurrent start/end requests.
    """

    _validate_user(user)

    # Read the relationship first without taking a row lock. The
    # scheduled-start service locks LiveClass before ClassroomSession;
    # use the same order here to reduce deadlock risk.
    session_link = (
        ClassroomSession.objects
        .only("pk", "live_class_id")
        .get(pk=session.pk)
    )

    scheduled_live_class = None

    if session_link.live_class_id is not None:
        try:
            scheduled_live_class = (
                LiveClass.objects
                .select_for_update()
                .get(pk=session_link.live_class_id)
            )
        except LiveClass.DoesNotExist:
            raise ClassroomStateError(
                "The scheduled LiveClass linked to this classroom no longer exists."
            )

    session = (
        ClassroomSession.objects
        .select_for_update()
        .select_related("live_class", "live_class__teacher")
        .get(pk=session.pk)
    )

    if not can_end_session(user, session):
        raise ClassroomPermissionError(
            "You are not authorized to end this classroom."
        )

    if session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "Only a live classroom can be ended."
        )

    reason = _validate_reason(reason)
    now = timezone.now()

    session.status = ClassroomSession.Status.ENDED
    session.ended_at = now
    session.end_reason = reason
    session.save(
        update_fields=[
            "status",
            "ended_at",
            "end_reason",
            "updated_at",
        ]
    )

    # Keep the scheduled class lifecycle in sync with the classroom.
    # Standalone development sessions have no linked LiveClass and
    # therefore do not modify the live_classes app.
    if scheduled_live_class is not None:
        live_class_update_fields = []

        if scheduled_live_class.actual_end_at is None:
            scheduled_live_class.actual_end_at = now
            live_class_update_fields.append("actual_end_at")

        # The existing LiveClassStatus choices do not include a
        # separate LIVE state. A started class remains CONFIRMED while
        # live and becomes COMPLETED when the host ends the session.
        if scheduled_live_class.status == LiveClassStatus.CONFIRMED:
            scheduled_live_class.status = LiveClassStatus.COMPLETED
            live_class_update_fields.append("status")

        if live_class_update_fields:
            live_class_update_fields.append("updated_at")
            scheduled_live_class.save(
                update_fields=live_class_update_fields
            )

    ClassroomParticipant.objects.filter(
        session=session,
        status__in=[
            ClassroomParticipant.Status.JOINED,
            ClassroomParticipant.Status.DISCONNECTED,
            ClassroomParticipant.Status.WAITING,
        ],
    ).update(
        status=ClassroomParticipant.Status.LEFT,
        connection_state=(
            ClassroomParticipant.ConnectionState.DISCONNECTED
        ),
        last_left_at=now,
        updated_at=now,
    )

    _record_action(
        session=session,
        performed_by=user,
        action_type=ClassroomAction.ActionType.SESSION_ENDED,
        reason=reason,
    )

    return session


# ============================================================
# PARTICIPANT WARNINGS
# ============================================================

@transaction.atomic
def issue_warning(user, session, participant, reason=""):
    """
    Issue a warning to a participant.

    On the third warning, the participant is blocked.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if not can_manage_participants(user, session):
        raise ClassroomPermissionError(
            "You cannot manage participants in this classroom."
        )

    participant = (
        ClassroomParticipant.objects
        .select_for_update()
        .get(pk=participant.pk, session=session)
    )

    if participant.role != ClassroomParticipant.Role.STUDENT:
        raise ClassroomValidationError(
            "Warnings through this service are for students only."
        )

    if participant.is_blocked:
        raise ClassroomStateError(
            "This participant is already blocked."
        )

    reason = _validate_reason(reason)

    participant.warning_count += 1
    participant.save(
        update_fields=[
            "warning_count",
            "updated_at",
        ]
    )

    _record_action(
        session=session,
        performed_by=user,
        participant=participant,
        action_type=ClassroomAction.ActionType.WARNING,
        reason=reason,
        metadata={
            "warning_count": participant.warning_count,
        },
    )

    if participant.warning_count >= 3:
        block_participant(
            user=user,
            session=session,
            participant=participant,
            reason="Automatically blocked after three warnings.",
        )

    return participant


# ============================================================
# BLOCK PARTICIPANT
# ============================================================

@transaction.atomic
def block_participant(user, session, participant, reason=""):
    """
    Block a student from the classroom.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if not can_manage_participants(user, session):
        raise ClassroomPermissionError(
            "You cannot manage participants in this classroom."
        )

    participant = (
        ClassroomParticipant.objects
        .select_for_update()
        .get(pk=participant.pk, session=session)
    )

    if participant.role != ClassroomParticipant.Role.STUDENT:
        raise ClassroomValidationError(
            "Classroom hosts cannot be blocked through this service."
        )

    if participant.is_blocked:
        raise ClassroomStateError(
            "This participant is already blocked."
        )

    reason = _validate_reason(reason)
    now = timezone.now()

    participant.is_blocked = True
    participant.blocked_at = now
    participant.block_reason = reason
    participant.status = ClassroomParticipant.Status.BLOCKED
    participant.connection_state = (
        ClassroomParticipant.ConnectionState.DISCONNECTED
    )
    participant.last_left_at = now

    participant.save(
        update_fields=[
            "is_blocked",
            "blocked_at",
            "block_reason",
            "status",
            "connection_state",
            "last_left_at",
            "updated_at",
        ]
    )

    _record_action(
        session=session,
        performed_by=user,
        participant=participant,
        action_type=ClassroomAction.ActionType.BLOCK,
        reason=reason,
    )

    return participant


# ============================================================
# UNBLOCK PARTICIPANT
# ============================================================

@transaction.atomic
def unblock_participant(user, session, participant, reason=""):
    """
    Remove a classroom block.

    The participant returns to LEFT status.
    They must explicitly rejoin the classroom.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if not can_manage_participants(user, session):
        raise ClassroomPermissionError(
            "You cannot manage participants in this classroom."
        )

    participant = (
        ClassroomParticipant.objects
        .select_for_update()
        .get(pk=participant.pk, session=session)
    )

    if not participant.is_blocked:
        raise ClassroomStateError(
            "This participant is not blocked."
        )

    reason = _validate_reason(reason)

    participant.is_blocked = False
    participant.blocked_at = None
    participant.block_reason = ""
    participant.status = ClassroomParticipant.Status.LEFT
    participant.connection_state = (
        ClassroomParticipant.ConnectionState.DISCONNECTED
    )

    participant.save(
        update_fields=[
            "is_blocked",
            "blocked_at",
            "block_reason",
            "status",
            "connection_state",
            "updated_at",
        ]
    )

    _record_action(
        session=session,
        performed_by=user,
        participant=participant,
        action_type=ClassroomAction.ActionType.UNBLOCK,
        reason=reason,
    )

    return participant


# ============================================================
# REMOVE PARTICIPANT
# ============================================================

@transaction.atomic
def remove_participant(user, session, participant, reason=""):
    """
    Remove a student from the current classroom.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if not can_manage_participants(user, session):
        raise ClassroomPermissionError(
            "You cannot manage participants in this classroom."
        )

    participant = (
        ClassroomParticipant.objects
        .select_for_update()
        .get(pk=participant.pk, session=session)
    )

    if participant.role != ClassroomParticipant.Role.STUDENT:
        raise ClassroomValidationError(
            "Classroom hosts cannot be removed through this service."
        )

    reason = _validate_reason(reason)
    now = timezone.now()

    participant.status = ClassroomParticipant.Status.REMOVED
    participant.connection_state = (
        ClassroomParticipant.ConnectionState.DISCONNECTED
    )
    participant.last_left_at = now

    participant.save(
        update_fields=[
            "status",
            "connection_state",
            "last_left_at",
            "updated_at",
        ]
    )

    _record_action(
        session=session,
        performed_by=user,
        participant=participant,
        action_type=ClassroomAction.ActionType.REMOVE,
        reason=reason,
    )

    return participant


# ============================================================
# STUDENT CHAT CONTROL
# ============================================================

@transaction.atomic
def set_student_chat_enabled(user, session, enabled):
    """
    Enable or disable student chat for a live classroom.
    """

    _validate_user(user)

    if not isinstance(enabled, bool):
        raise ClassroomValidationError(
            "Chat enabled value must be true or false."
        )

    session = (
        ClassroomSession.objects
        .select_for_update()
        .get(pk=session.pk)
    )

    if not can_control_student_chat(user, session):
        raise ClassroomPermissionError(
            "You cannot control student chat in this classroom."
        )

    if session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "Chat controls are available only during a live classroom."
        )

    if session.student_chat_enabled == enabled:
        return session

    session.student_chat_enabled = enabled
    session.save(
        update_fields=[
            "student_chat_enabled",
            "updated_at",
        ]
    )

    _record_action(
        session=session,
        performed_by=user,
        action_type=(
            ClassroomAction.ActionType.CHAT_ENABLED
            if enabled
            else ClassroomAction.ActionType.CHAT_DISABLED
        ),
    )

    return session

# ============================================================
# LIVEKIT ROOM AND PARTICIPANT ADMISSION
# ============================================================

@transaction.atomic
def admit_student_to_classroom(user, session):
    """
    Admit an eligible student to a scheduled, currently-live classroom.

    Access is tied to the exact batch attached to the scheduled LiveClass.
    Standalone development classrooms do not admit students through this
    function; they require a separate explicit authorization workflow.

    The function creates or reuses the unique (session, user) participant
    record. It does not create the provider room or issue a LiveKit token.
    """

    _validate_user(user)

    if is_authorized_admin(user) or is_authorized_teacher(user):
        raise ClassroomPermissionError(
            "This admission flow is reserved for student accounts."
        )

    from orders.models import StudentBatchPurchase

    locked_session = (
        ClassroomSession.objects
        .select_for_update()
        .select_related("live_class", "live_class__batch")
        .get(pk=session.pk)
    )

    if locked_session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "This classroom is not currently live."
        )

    if locked_session.live_class_id is None:
        raise ClassroomPermissionError(
            "Students cannot join standalone development classrooms."
        )

    live_class = locked_session.live_class

    if live_class.actual_end_at is not None:
        raise ClassroomStateError(
            "This scheduled class has already ended."
        )

    if live_class.status != LiveClassStatus.CONFIRMED:
        raise ClassroomStateError(
            "This scheduled class is no longer available to join."
        )

    has_active_purchase = StudentBatchPurchase.objects.filter(
        student=user,
        batch_id=live_class.batch_id,
        status=StudentBatchPurchase.Status.ACTIVE,
    ).exists()

    if not has_active_purchase:
        raise ClassroomPermissionError(
            "You need an active purchase for this batch to join the class."
        )

    now = timezone.now()

    participant, created = ClassroomParticipant.objects.get_or_create(
        session=locked_session,
        user=user,
        defaults={
            "role": ClassroomParticipant.Role.STUDENT,
            "status": ClassroomParticipant.Status.JOINED,
            "connection_state": (
                ClassroomParticipant.ConnectionState.CONNECTED
            ),
            "first_joined_at": now,
            "last_joined_at": now,
            "last_seen_at": now,
        },
    )

    if not created:
        if participant.role != ClassroomParticipant.Role.STUDENT:
            raise ClassroomPermissionError(
                "This account has an incompatible classroom participant role."
            )

        if (
            participant.is_blocked
            or participant.status in (
                ClassroomParticipant.Status.BLOCKED,
                ClassroomParticipant.Status.REMOVED,
            )
        ):
            raise ClassroomPermissionError(
                "You are blocked or removed from this classroom."
            )

        participant.status = ClassroomParticipant.Status.JOINED
        participant.connection_state = (
            ClassroomParticipant.ConnectionState.CONNECTED
        )
        if participant.first_joined_at is None:
            participant.first_joined_at = now
        participant.last_joined_at = now
        participant.last_seen_at = now
        participant.save(
            update_fields=[
                "status",
                "connection_state",
                "first_joined_at",
                "last_joined_at",
                "last_seen_at",
                "updated_at",
            ]
        )

    return participant


def ensure_classroom_livekit_room(session):
    """
    Ensure that the provider room exists for an already-activated session.

    This is deliberately outside a database transaction because it performs
    a network operation against the LiveKit server.
    """

    session = (
        ClassroomSession.objects
        .select_related("live_class")
        .get(pk=session.pk)
    )

    if session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "A LiveKit room can only be prepared for a live classroom."
        )

    if not session.provider_room_name:
        raise ClassroomValidationError(
            "This classroom does not have a LiveKit room name."
        )

    if session.provider != ClassroomSession.Provider.LIVEKIT:
        raise ClassroomStateError(
            "This classroom is not configured to use LiveKit."
        )

    try:
        from asgiref.sync import async_to_sync
        from .livekit_service import ensure_livekit_room

        async_to_sync(ensure_livekit_room)(session)
    except Exception as error:
        raise ClassroomStateError(
            "The classroom is active, but its LiveKit room could not be "
            f"prepared: {error}"
        ) from error

    return session


def create_livekit_participant_token(user, session, participant=None):
    """
    Prepare the LiveKit room and issue a token for an already-authorized
    classroom participant.

    Student admission must first pass through admit_student_to_classroom().
    Hosts must already have been registered by the existing host-start flow.
    Token permissions are determined by livekit_service.py from the stored
    participant role; students must remain subscribe-only.
    """

    _validate_user(user)

    session = (
        ClassroomSession.objects
        .select_related("live_class")
        .get(pk=session.pk)
    )

    if session.status != ClassroomSession.Status.LIVE:
        raise ClassroomStateError(
            "This classroom is not currently live."
        )

    if participant is None:
        participant = (
            ClassroomParticipant.objects
            .filter(session=session, user=user)
            .first()
        )

    if participant is None or participant.user_id != user.pk:
        raise ClassroomPermissionError(
            "You are not registered as a participant in this classroom."
        )

    if participant.session_id != session.pk:
        raise ClassroomPermissionError(
            "The participant record does not belong to this classroom."
        )

    if participant.is_blocked or participant.status in (
        ClassroomParticipant.Status.BLOCKED,
        ClassroomParticipant.Status.REMOVED,
    ):
        raise ClassroomPermissionError(
            "You are not allowed to enter this classroom."
        )

    if participant.status != ClassroomParticipant.Status.JOINED:
        raise ClassroomStateError(
            "Join or rejoin the classroom before requesting a LiveKit token."
        )

    ensure_classroom_livekit_room(session)

    try:
        from .livekit_service import generate_participant_token

        token = generate_participant_token(session, participant)
    except Exception as error:
        raise ClassroomStateError(
            f"Could not generate the LiveKit participant token: {error}"
        ) from error

    from django.conf import settings

    return {
        "token": token,
        "server_url": settings.LIVEKIT_WS_URL,
        "room_name": session.provider_room_name,
        "session_uuid": str(session.session_uuid),
        "participant_id": participant.pk,
        "role": participant.role,
        "student_chat_enabled": session.student_chat_enabled,
    }