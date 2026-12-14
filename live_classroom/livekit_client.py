
"""
NeoLearner LiveKit API Client.

Provides server-side operations for creating, retrieving,
listing and deleting LiveKit rooms.

API credentials must never be exposed to browser JavaScript.
"""

from django.conf import settings
from livekit import api


class LiveKitConfigurationError(Exception):
    """Raised when LiveKit configuration is missing or invalid."""


class LiveKitOperationError(Exception):
    """Raised when a LiveKit API operation fails."""


def _get_livekit_client():
    """
    Build a LiveKit API client using Django settings.
    """

    api_url = getattr(settings, "LIVEKIT_API_URL", "")
    api_key = getattr(settings, "LIVEKIT_API_KEY", "")
    api_secret = getattr(settings, "LIVEKIT_API_SECRET", "")

    if not api_url or not api_key or not api_secret:
        raise LiveKitConfigurationError(
            "LiveKit API URL, API key or API secret is missing."
        )

    return api.LiveKitAPI(
        url=api_url,
        api_key=api_key,
        api_secret=api_secret,
    )


async def get_room(room_name):
    """
    Retrieve a room by its exact name.

    Returns:
        Room information if found, otherwise None.
    """

    if not room_name or not room_name.strip():
        raise ValueError("A valid LiveKit room name is required.")

    try:
        async with _get_livekit_client() as livekit:
            result = await livekit.room.list_rooms(
                api.ListRoomsRequest(
                    names=[room_name],
                )
            )

            return result.rooms[0] if result.rooms else None

    except LiveKitConfigurationError:
        raise
    except Exception as exc:
        raise LiveKitOperationError(
            f"Could not retrieve LiveKit room: {exc}"
        ) from exc


async def create_room(
    room_name,
    empty_timeout=300,
    max_participants=100,
):
    """
    Create a LiveKit room.

    If the room already exists, return its existing information.

    Args:
        room_name: Unique NeoLearner room identity.
        empty_timeout: Seconds before an empty room is closed.
        max_participants: Maximum room participant count.

    Returns:
        LiveKit room information.
    """

    if not room_name or not room_name.strip():
        raise ValueError("A valid LiveKit room name is required.")

    if empty_timeout < 0:
        raise ValueError("Empty timeout cannot be negative.")

    if max_participants < 1:
        raise ValueError("Maximum participants must be at least 1.")

    try:
        async with _get_livekit_client() as livekit:

            # Avoid creating a duplicate room.
            existing = await livekit.room.list_rooms(
                api.ListRoomsRequest(
                    names=[room_name],
                )
            )

            if existing.rooms:
                return existing.rooms[0]

            result = await livekit.room.create_room(
                api.CreateRoomRequest(
                    name=room_name,
                    empty_timeout=empty_timeout,
                    max_participants=max_participants,
                )
            )

            return result

    except LiveKitConfigurationError:
        raise
    except Exception as exc:
        raise LiveKitOperationError(
            f"Could not create LiveKit room: {exc}"
        ) from exc


async def list_rooms():
    """
    Retrieve all currently active LiveKit rooms.

    Returns:
        List of LiveKit room information objects.
    """

    try:
        async with _get_livekit_client() as livekit:
            result = await livekit.room.list_rooms(
                api.ListRoomsRequest()
            )

            return result.rooms

    except LiveKitConfigurationError:
        raise
    except Exception as exc:
        raise LiveKitOperationError(
            f"Could not list LiveKit rooms: {exc}"
        ) from exc


async def delete_room(room_name):
    """
    Delete a LiveKit room.

    This operation disconnects participants currently
    connected to the specified room.

    Only call this when NeoLearner has authorized the
    classroom lifecycle operation.
    """

    if not room_name or not room_name.strip():
        raise ValueError("A valid LiveKit room name is required.")

    try:
        async with _get_livekit_client() as livekit:
            await livekit.room.delete_room(
                api.DeleteRoomRequest(
                    room=room_name,
                )
            )

            return True

    except LiveKitConfigurationError:
        raise
    except Exception as exc:
        raise LiveKitOperationError(
            f"Could not delete LiveKit room: {exc}"
        ) from exc
