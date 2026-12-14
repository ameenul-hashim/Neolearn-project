
import uuid

from django.conf import settings
from django.db import models


def generate_livekit_room_name():
    """
    Generate a stable, unique LiveKit room name for this
    NeoLearner classroom session.

    This generates the room identity only. It does not
    create the actual room on the LiveKit server.
    """
    return f"neolearner-room-{uuid.uuid4().hex}"


class ClassroomSession(models.Model):
    """
    NeoLearner classroom session linked to a scheduled LiveClass.

    Each scheduled LiveClass can have only one ClassroomSession.
    The session UUID is NeoLearner's internal classroom identity.
    The provider room name identifies its LiveKit room.
    """

    class Status(models.TextChoices):
        CREATED = "created", "Created"
        LIVE = "live", "Live"
        ENDED = "ended", "Ended"
        FAILED = "failed", "Failed"

    class HostRole(models.TextChoices):
        ADMIN = "admin", "Admin"
        TEACHER = "teacher", "Teacher"

    class Provider(models.TextChoices):
        LIVEKIT = "livekit", "LiveKit"

    # Link to the existing scheduled slot.
    # Nullable temporarily to preserve any existing standalone
    # development sessions during the initial migration.
    live_class = models.OneToOneField(
        "live_classes.LiveClass",
        on_delete=models.PROTECT,
        related_name="classroom_session",
        null=True,
        blank=True,
    )

    # Unique NeoLearner classroom identity.
    session_uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )

    # Classroom information.
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.CREATED,
        db_index=True,
    )

    # User responsible for creating the classroom session.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_classroom_sessions",
    )

    # First authorized host to activate the session.
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="activated_classroom_sessions",
    )

    activated_by_role = models.CharField(
        max_length=20,
        choices=HostRole.choices,
        blank=True,
    )

    # Streaming provider.
    provider = models.CharField(
        max_length=20,
        choices=Provider.choices,
        default=Provider.LIVEKIT,
    )

    # Stable LiveKit room identity.
    # This is NOT the actual LiveKit room creation operation.
    provider_room_name = models.CharField(
        max_length=255,
        unique=True,
        default=generate_livekit_room_name,
        null=True,
        blank=True,
    )

    # Classroom controls.
    student_chat_enabled = models.BooleanField(default=True)

    # Lifecycle timestamps.
    created_at = models.DateTimeField(auto_now_add=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    end_reason = models.TextField(blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["created_by", "status"]),
        ]

    def __str__(self):
        if self.live_class_id:
            return (
                f"{self.live_class.slot_id} - "
                f"{self.session_uuid}"
            )

        return f"{self.title} ({self.session_uuid})"


class ClassroomParticipant(models.Model):
    """
    Tracks users participating in a classroom session.
    """

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        TEACHER = "teacher", "Teacher"
        STUDENT = "student", "Student"

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting"
        JOINED = "joined", "Joined"
        LEFT = "left", "Left"
        DISCONNECTED = "disconnected", "Disconnected"
        REMOVED = "removed", "Removed"
        BLOCKED = "blocked", "Blocked"

    class ConnectionState(models.TextChoices):
        CONNECTING = "connecting", "Connecting"
        CONNECTED = "connected", "Connected"
        RECONNECTING = "reconnecting", "Reconnecting"
        DISCONNECTED = "disconnected", "Disconnected"

    session = models.ForeignKey(
        ClassroomSession,
        on_delete=models.CASCADE,
        related_name="participants",
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="classroom_participations",
    )

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.WAITING,
        db_index=True,
    )

    connection_state = models.CharField(
        max_length=20,
        choices=ConnectionState.choices,
        default=ConnectionState.DISCONNECTED,
    )

    # Participant session controls.
    warning_count = models.PositiveSmallIntegerField(default=0)

    is_blocked = models.BooleanField(default=False)
    blocked_at = models.DateTimeField(null=True, blank=True)
    block_reason = models.TextField(blank=True)

    # Participation timestamps.
    first_joined_at = models.DateTimeField(null=True, blank=True)
    last_joined_at = models.DateTimeField(null=True, blank=True)
    last_left_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "user"],
                name="unique_classroom_session_user",
            ),
        ]
        indexes = [
            models.Index(fields=["session", "status"]),
            models.Index(fields=["session", "role"]),
            models.Index(fields=["user", "status"]),
        ]

    def __str__(self):
        return f"{self.user} - {self.session.title}"


class ClassroomAction(models.Model):
    """
    Records warnings, restrictions and administrative actions
    within a particular classroom session.
    """

    class ActionType(models.TextChoices):
        WARNING = "warning", "Warning"
        BLOCK = "block", "Block"
        UNBLOCK = "unblock", "Remove Block"
        REMOVE = "remove", "Remove Participant"
        CHAT_ENABLED = "chat_enabled", "Student Chat Enabled"
        CHAT_DISABLED = "chat_disabled", "Student Chat Disabled"
        SESSION_ENDED = "session_ended", "Session Ended"

    session = models.ForeignKey(
        ClassroomSession,
        on_delete=models.CASCADE,
        related_name="actions",
    )

    participant = models.ForeignKey(
        ClassroomParticipant,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="actions",
    )

    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="performed_classroom_actions",
    )

    action_type = models.CharField(
        max_length=30,
        choices=ActionType.choices,
        db_index=True,
    )

    reason = models.TextField(blank=True)

    metadata = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["session", "action_type"]),
            models.Index(fields=["participant", "created_at"]),
        ]

    def __str__(self):
        return f"{self.action_type} - {self.session.title}"


class ClassroomRecording(models.Model):
    """
    Recording lifecycle and private storage metadata
    for a classroom session.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        STARTING = "starting", "Starting"
        RECORDING = "recording", "Recording"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    class StorageProvider(models.TextChoices):
        CLOUDINARY = "cloudinary", "Cloudinary"
        S3 = "s3", "Amazon S3"
        OTHER = "other", "Other"

    session = models.OneToOneField(
        ClassroomSession,
        on_delete=models.CASCADE,
        related_name="recording",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )

    provider = models.CharField(
        max_length=20,
        default="livekit",
    )

    provider_recording_id = models.CharField(
        max_length=255,
        blank=True,
    )

    storage_provider = models.CharField(
        max_length=20,
        choices=StorageProvider.choices,
        blank=True,
    )

    # Private storage reference; never expose directly to students.
    private_storage_key = models.CharField(
        max_length=500,
        blank=True,
    )

    duration_seconds = models.PositiveIntegerField(default=0)

    file_size_bytes = models.PositiveBigIntegerField(default=0)

    failure_reason = models.TextField(blank=True)

    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
        ]

    def __str__(self):
        return f"Recording - {self.session.title} ({self.status})"
