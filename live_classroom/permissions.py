from admins.models import AdminProfile, Teacher


def is_active_user(user):
    return bool(
        user
        and user.is_authenticated
        and user.is_active
    )


def is_authorized_admin(user):
    """
    Only a registered NeoLearner Admin or superuser
    can perform administrative classroom operations.

    Django staff status alone is not sufficient.
    """

    if not is_active_user(user):
        return False

    if user.is_superuser:
        return True

    return AdminProfile.objects.filter(user=user).exists()


def get_active_teacher(user):
    """
    Return the teacher profile belonging to an active,
    non-blocked teacher account.
    """

    if not is_active_user(user):
        return None

    try:
        teacher = Teacher.objects.get(user=user)
    except Teacher.DoesNotExist:
        return None

    if teacher.is_blocked:
        return None

    return teacher


def is_authorized_teacher(user):
    return get_active_teacher(user) is not None


def _is_assigned_teacher(teacher, session):
    """
    Return True when the active teacher is assigned to the
    scheduled LiveClass linked to this classroom session.

    Standalone development sessions do not have a scheduled
    LiveClass relationship and are handled separately.
    """

    if teacher is None or session is None:
        return False

    live_class = getattr(session, "live_class", None)

    if live_class is None:
        return False

    return getattr(live_class, "teacher_id", None) == teacher.pk


def _is_standalone_session(session):
    """
    A standalone session is one that is not linked to a
    scheduled LiveClass.
    """

    return (
        session is not None
        and getattr(session, "live_class_id", None) is None
    )


def can_create_classroom(user):
    """
    Admins and active teachers can create standalone
    development classroom sessions.
    """

    return (
        is_authorized_admin(user)
        or is_authorized_teacher(user)
    )


def can_activate_session(user, session):
    """
    Admins can activate a classroom.

    For scheduled classes, only the active teacher assigned
    to the linked LiveClass can activate it.

    For standalone development sessions, the teacher who
    created the session can activate it.
    """

    if not is_active_user(user) or session is None:
        return False

    if session.status != session.Status.CREATED:
        return False

    if is_authorized_admin(user):
        return True

    teacher = get_active_teacher(user)

    if teacher is None:
        return False

    if not _is_standalone_session(session):
        return _is_assigned_teacher(teacher, session)

    return session.created_by_id == user.id


def can_end_session(user, session):
    """
    Admins can end a live classroom.

    For scheduled classes, the active assigned teacher can
    end the session. For standalone development sessions,
    the creator or activating teacher can end it.
    """

    if not is_active_user(user) or session is None:
        return False

    if session.status != session.Status.LIVE:
        return False

    if is_authorized_admin(user):
        return True

    teacher = get_active_teacher(user)

    if teacher is None:
        return False

    if not _is_standalone_session(session):
        return _is_assigned_teacher(teacher, session)

    return (
        session.created_by_id == user.id
        or session.activated_by_id == user.id
    )


def can_manage_participants(user, session):
    """
    Only authorized classroom hosts can manage participant
    restrictions and warnings.

    For scheduled classes, the active assigned teacher and
    authorized admins are the classroom hosts.
    """

    if not is_active_user(user) or session is None:
        return False

    if session.status != session.Status.LIVE:
        return False

    if is_authorized_admin(user):
        return True

    teacher = get_active_teacher(user)

    if teacher is None:
        return False

    if not _is_standalone_session(session):
        return _is_assigned_teacher(teacher, session)

    return (
        session.created_by_id == user.id
        or session.activated_by_id == user.id
    )


def can_control_student_chat(user, session):
    return can_manage_participants(user, session)


def can_join_as_student(user, session):
    """
    Student access is deliberately disabled until the
    scheduled classroom is connected to the batch purchase
    and enrollment eligibility checks.

    A StudentProfile alone is not proof of purchase.
    """

    return False