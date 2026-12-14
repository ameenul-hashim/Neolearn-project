
"""
NeoLearner LiveKit Classroom Service.

Connects NeoLearner ClassroomSession and ClassroomParticipant
records to actual LiveKit rooms and secure participant tokens.

API credentials remain exclusively on the Django server.
"""

from datetime import timedelta

from django.conf import settings

from livekit import api

from .models import (
    ClassroomSession,
    ClassroomParticipant,
)

from .livekit_client import (
    create_room,
    get_room,
    LiveKitConfigurationError,
    LiveKitOperationError,
)


# ============================================================
# EXCEPTIONS
# ============================================================

class LiveKitServiceError(Exception):
    """Base exception for NeoLearner LiveKit services."""


class LiveKitAccessError(LiveKitServiceError):
    """Raised when a participant is not authorized."""


class LiveKitSessionError(LiveKitServiceError):
    """Raised when the classroom session is invalid."""


# ============================================================
# CONFIGURATION
# ============================================================

DEFAULT_TOKEN_TTL_MINUTES = 30
DEFAULT_EMPTY_TIMEOUT = 300


def _get_room_configuration():
    """
    Read optional room configuration from Django settings.

    A maximum of zero means no application-level room limit.
    Actual server capacity must be load-tested separately.
    """

    empty_timeout = getattr(
        settings,
        "LIVEKIT_ROOM_EMPTY_TIMEOUT",
        DEFAULT_EMPTY_TIMEOUT,
    )

    max_participants = getattr(
        settings,
        "LIVEKIT_ROOM_MAX_PARTICIPANTS",
        0,
    )

    if empty_timeout < 0 or max_participants < 0:
        raise LiveKitServiceError(
            "LiveKit room configuration contains invalid values."
        )

    return empty_timeout, max_participants


# ============================================================
# SESSION VALIDATION
# ============================================================

def _validate_live_session(session):
    """
    Validate the NeoLearner classroom before provider operations.
    """

    if not isinstance(session, ClassroomSession):
        raise LiveKitSessionError(
            "A valid NeoLearner ClassroomSession is required."
        )

    if not session.pk:
        raise LiveKitSessionError(
            "The classroom session must be saved first."
        )

    if session.status != ClassroomSession.Status.LIVE:
        raise LiveKitSessionError(
            "Only active classroom sessions can use LiveKit."
        )

    if session.provider != ClassroomSession.Provider.LIVEKIT:
        raise LiveKitSessionError(
            "This classroom is not configured to use LiveKit."
        )

    if not session.provider_room_name:
        raise LiveKitSessionError(
            "The classroom does not have a LiveKit room name."
        )


# ============================================================
# CREATE OR RETRIEVE CLASSROOM ROOM
# ============================================================

async def ensure_livekit_room(session):
    """
    Create the actual LiveKit room for a NeoLearner session,
    or retrieve its existing room.

    This function does not activate a Django session.
    The existing NeoLearner session must already be LIVE.

    Returns:
        LiveKit room information.
    """

    _validate_live_session(session)

    room_name = session.provider_room_name

    try:
        existing_room = await get_room(room_name)

        if existing_room is not None:
            return existing_room

        empty_timeout, max_participants = (
            _get_room_configuration()
        )

        try:
            return await create_room(
                room_name=room_name,
                empty_timeout=empty_timeout,
                max_participants=max_participants,
            )

        except LiveKitOperationError:
            # Another authorized request may have created the
            # same room concurrently. Retrieve it if it exists.
            existing_room = await get_room(room_name)

            if existing_room is not None:
                return existing_room

            raise

    except (
        LiveKitConfigurationError,
        LiveKitOperationError,
        LiveKitServiceError,
    ):
        raise

    except Exception as exc:
        raise LiveKitServiceError(
            "Unable to prepare the LiveKit classroom room."
        ) from exc


# ============================================================
# PARTICIPANT AUTHORIZATION
# ============================================================

def _validate_participant(session, participant):
    """
    Validate an existing NeoLearner participant record.

    The caller must obtain this participant through an
    authorized Django view/service, not from an untrusted
    client-supplied role or user ID.
    """

    _validate_live_session(session)

    if not isinstance(participant, ClassroomParticipant):
        raise LiveKitAccessError(
            "A valid classroom participant is required."
        )

    if not participant.pk:
        raise LiveKitAccessError(
            "The participant record must be saved first."
        )

    if participant.session_id != session.pk:
        raise LiveKitAccessError(
            "This participant does not belong to this classroom."
        )

    if not participant.user_id:
        raise LiveKitAccessError(
            "The participant does not have a valid user account."
        )

    if not participant.user.is_active:
        raise LiveKitAccessError(
            "This user account is inactive."
        )

    if participant.is_blocked:
        raise LiveKitAccessError(
            "This participant is blocked from the classroom."
        )

    if participant.status in (
        ClassroomParticipant.Status.BLOCKED,
        ClassroomParticipant.Status.REMOVED,
        ClassroomParticipant.Status.LEFT,
    ):
        raise LiveKitAccessError(
            "This participant cannot join the classroom."
        )

    if participant.status != ClassroomParticipant.Status.JOINED:
        raise LiveKitAccessError(
            "The participant must be registered as joined "
            "before receiving a LiveKit token."
        )

    allowed_roles = {
        ClassroomParticipant.Role.ADMIN,
        ClassroomParticipant.Role.TEACHER,
        ClassroomParticipant.Role.STUDENT,
    }

    if participant.role not in allowed_roles:
        raise LiveKitAccessError(
            "The participant has an invalid classroom role."
        )


# ============================================================
# PARTICIPANT TOKEN GENERATION
# ============================================================

def generate_participant_token(
    session,
    participant,
    ttl_minutes=DEFAULT_TOKEN_TTL_MINUTES,
):
    """
    Generate a signed LiveKit JWT for an authorized participant.

    Permissions:

    ADMIN:
        Can subscribe to classroom media.
        Cannot publish audio/video.

    TEACHER:
        Can publish audio/video.
        Can subscribe to classroom media.

    STUDENT:
        Can subscribe to classroom media.
        Cannot publish audio/video.

    All roles can publish data packets for application
    communication. NeoLearner must enforce chat permissions
    through its backend separately.

    Returns:
        Signed JWT string.
    """

    _validate_participant(session, participant)

    if not isinstance(ttl_minutes, int) or ttl_minutes < 1:
        raise ValueError(
            "Token lifetime must be a positive number of minutes."
        )

    if ttl_minutes > 60:
        raise ValueError(
            "Token lifetime cannot exceed 60 minutes."
        )

    api_key = getattr(settings, "LIVEKIT_API_KEY", "")
    api_secret = getattr(settings, "LIVEKIT_API_SECRET", "")

    if not api_key or not api_secret:
        raise LiveKitConfigurationError(
            "LiveKit token credentials are not configured."
        )

    role = participant.role

    can_publish_media = (
        role == ClassroomParticipant.Role.TEACHER
    )

    # Admins monitor the classroom but do not publish media.
    # Students receive subscription-only media permissions.
    grants = api.VideoGrants(
        room_join=True,
        room=session.provider_room_name,
        can_publish=can_publish_media,
        can_subscribe=True,
        can_publish_data=True,
    )

    # Do not expose the user's full name as their LiveKit identity.
    # Use a stable account ID instead.
    identity = str(participant.user_id)

    display_name = (
        f"NeoLearner {role.title()}"
    )

    try:
        token = (
            api.AccessToken(
                api_key,
                api_secret,
            )
            .with_identity(identity)
            .with_name(display_name)
            .with_grants(grants)
            .with_ttl(
                timedelta(minutes=ttl_minutes)
            )
        )

        return token.to_jwt()

    except Exception as exc:
        raise LiveKitServiceError(
            "Could not generate the classroom participant token."
        ) from exc
