import secrets
import string

from django.db import models, IntegrityError, transaction

from django.contrib.auth.models import User

from cloudinary.models import CloudinaryField
from django.utils import timezone

from admins.models import Batch, Subject

from teachers.models import Teacher


# ============================================================
# COMMON STATUS
# ============================================================

STATUS_CHOICES = [
    ("draft", "Draft"),
    ("published", "Published"),
]


# ============================================================
# COMMON TIMELINE ACTOR SNAPSHOT HELPERS
# ============================================================


def get_admin_display_name(user):
    """
    Return the best available display name for an admin User.
    """

    if not user:
        return ""

    full_name = user.get_full_name().strip()

    if full_name:
        return full_name

    return user.username


def get_teacher_display_name(teacher):
    """
    Return the teacher's stored full name.
    """

    if not teacher:
        return ""

    full_name = getattr(teacher, "full_name", "")

    if full_name:
        return full_name.strip()

    if getattr(teacher, "user", None):
        user = teacher.user

        full_name = user.get_full_name().strip()

        if full_name:
            return full_name

        return user.username

    return ""


def get_actor_snapshot(admin=None, teacher=None):
    """
    Return immutable timeline actor information.

    Returns:
        (name, role)
    """

    if admin:
        return get_admin_display_name(admin), "Admin"

    if teacher:
        return get_teacher_display_name(teacher), "Teacher"

    return "", ""


# ============================================================
# COURSE CHAPTER
# ============================================================


class CourseChapter(models.Model):

    STATUS_CHOICES = STATUS_CHOICES

    batch = models.ForeignKey(
        Batch,
        on_delete=models.CASCADE,
        related_name="course_chapters",
    )

    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="course_chapters",
    )

    chapter_name = models.CharField(
        max_length=100,
    )

    chapter_description = models.CharField(
        max_length=250,
    )

    chapter_order = models.PositiveIntegerField(
        default=1,
    )

    status = models.CharField(
        max_length=15,
        choices=STATUS_CHOICES,
        default="draft",
    )

    # --------------------------------------------------------
    # ORIGINAL CREATOR
    # --------------------------------------------------------

    created_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_chapters_created_as_admin",
    )

    created_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_chapters_created_as_teacher",
    )

    # --------------------------------------------------------
    # LAST UPDATER
    # --------------------------------------------------------

    updated_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_chapters_updated_as_admin",
    )

    updated_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_chapters_updated_as_teacher",
    )

    # --------------------------------------------------------
    # TIMESTAMPS
    # --------------------------------------------------------

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "chapter_order",
            "pk",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "batch",
                    "subject",
                    "chapter_name",
                ],
                name="unique_chapter_name_per_batch_subject",
            ),
        ]

    def __str__(self):
        return self.chapter_name


# ============================================================
# CHAPTER CHANGE / TIMELINE
# ============================================================


class ChapterChangeLog(models.Model):

    ACTION_CHOICES = [
        ("created", "Created"),
        ("updated", "Updated"),
        ("order_changed", "Order Changed"),
    ]

    chapter = models.ForeignKey(
        CourseChapter,
        on_delete=models.CASCADE,
        related_name="change_logs",
    )

    # --------------------------------------------------------
    # LIVE ACTOR REFERENCES
    # --------------------------------------------------------

    changed_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="chapter_changes_as_admin",
    )

    changed_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="chapter_changes_as_teacher",
    )

    # --------------------------------------------------------
    # IMMUTABLE ACTOR SNAPSHOT
    # --------------------------------------------------------

    changed_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    changed_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    # --------------------------------------------------------
    # CHANGE INFORMATION
    # --------------------------------------------------------

    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES,
    )

    field_name = models.CharField(
        max_length=100,
        blank=True,
    )

    old_value = models.TextField(
        blank=True,
    )

    new_value = models.TextField(
        blank=True,
    )

    change_summary = models.TextField(
        blank=True,
    )

    changed_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = [
            "-changed_at",
            "-id",
        ]

    def save(self, *args, **kwargs):
        """
        Save the actor's name and role as a permanent snapshot.

        For an existing timeline entry, the stored snapshot is not
        overwritten if it already exists.
        """

        if not self.changed_by_name or not self.changed_by_role:

            name, role = get_actor_snapshot(
                admin=self.changed_by_admin,
                teacher=self.changed_by_teacher,
            )

            if name:
                self.changed_by_name = name

            if role:
                self.changed_by_role = role

        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.chapter.chapter_name} - "
            f"{self.get_action_display()}"
        )


# ============================================================
# CHAPTER VIDEO
# ============================================================


class ChapterVideo(models.Model):

    STATUS_CHOICES = STATUS_CHOICES

    chapter = models.ForeignKey(
        CourseChapter,
        on_delete=models.CASCADE,
        related_name="videos",
    )

    video_name = models.CharField(
        max_length=100,
    )

    video_description = models.CharField(
        max_length=250,
    )

    # --------------------------------------------------------
    # VIDEO FILE
    # --------------------------------------------------------

    video_file = CloudinaryField(
        "video",
        resource_type="video",
        folder="neolearn/videos",
    )

    video_order = models.PositiveIntegerField(
        default=1,
    )

    status = models.CharField(
        max_length=15,
        choices=STATUS_CHOICES,
        default="draft",
    )

    # --------------------------------------------------------
    # LEARNING PROGRESS SETTINGS
    # --------------------------------------------------------

    is_required = models.BooleanField(
        default=True,
        help_text="Required videos count towards student learning progress.",
    )

    content_version = models.PositiveIntegerField(
        default=1,
        help_text="Version of the actual video learning material.",
    )

    # --------------------------------------------------------
    # ORIGINAL CREATOR
    # --------------------------------------------------------

    created_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_videos_created_as_admin",
    )

    created_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_videos_created_as_teacher",
    )

    # --------------------------------------------------------
    # LAST UPDATER
    # --------------------------------------------------------

    updated_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_videos_updated_as_admin",
    )

    updated_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_videos_updated_as_teacher",
    )

    # --------------------------------------------------------
    # TIMESTAMPS
    # --------------------------------------------------------

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "video_order",
            "pk",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "chapter",
                    "video_name",
                ],
                name="unique_video_name_per_chapter",
            ),
        ]

    def __str__(self):
        return self.video_name


# ============================================================
# VIDEO CHANGE / TIMELINE
# ============================================================


class VideoChangeLog(models.Model):

    ACTION_CHOICES = [
        ("created", "Created"),
        ("updated", "Updated"),
        ("order_changed", "Order Changed"),
    ]

    video = models.ForeignKey(
        ChapterVideo,
        on_delete=models.CASCADE,
        related_name="change_logs",
    )

    # --------------------------------------------------------
    # LIVE ACTOR REFERENCES
    # --------------------------------------------------------

    changed_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="video_changes_as_admin",
    )

    changed_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="video_changes_as_teacher",
    )

    # --------------------------------------------------------
    # IMMUTABLE ACTOR SNAPSHOT
    # --------------------------------------------------------

    changed_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    changed_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    # --------------------------------------------------------
    # CHANGE INFORMATION
    # --------------------------------------------------------

    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES,
    )

    field_name = models.CharField(
        max_length=100,
        blank=True,
    )

    old_value = models.TextField(
        blank=True,
    )

    new_value = models.TextField(
        blank=True,
    )

    change_summary = models.TextField(
        blank=True,
    )

    changed_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = [
            "-changed_at",
            "-id",
        ]

        indexes = [
            models.Index(
                fields=[
                    "video",
                    "changed_at",
                ]
            ),
        ]

    def save(self, *args, **kwargs):
        """
        Save the actor's name and role as a permanent snapshot.
        """

        if not self.changed_by_name or not self.changed_by_role:

            name, role = get_actor_snapshot(
                admin=self.changed_by_admin,
                teacher=self.changed_by_teacher,
            )

            if name:
                self.changed_by_name = name

            if role:
                self.changed_by_role = role

        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.video.video_name} - "
            f"{self.get_action_display()}"
        )


# ============================================================
# CHAPTER PDF
# ============================================================


class ChapterPDF(models.Model):

    STATUS_CHOICES = STATUS_CHOICES

    chapter = models.ForeignKey(
        CourseChapter,
        on_delete=models.CASCADE,
        related_name="pdfs",
    )

    pdf_name = models.CharField(
        max_length=100,
    )

    pdf_description = models.CharField(
        max_length=250,
    )

    # --------------------------------------------------------
    # PDF FILE
    # --------------------------------------------------------
    # IMPORTANT:
    # PDF files are stored in Cloudinary as RAW resources.
    # --------------------------------------------------------

    pdf_file = CloudinaryField(
        "pdf",
        resource_type="raw",
        folder="neolearn/pdfs",
    )

    # --------------------------------------------------------
    # PDF THUMBNAIL
    # --------------------------------------------------------

    pdf_thumbnail = CloudinaryField(
        "pdf_thumbnail",
        resource_type="image",
        folder="neolearn/pdf_thumbnails",
        blank=True,
        null=True,
    )

    pdf_order = models.PositiveIntegerField(
        default=1,
    )

    status = models.CharField(
        max_length=15,
        choices=STATUS_CHOICES,
        default="draft",
    )

    # --------------------------------------------------------
    # LEARNING PROGRESS SETTINGS
    # --------------------------------------------------------

    is_required = models.BooleanField(
        default=True,
        help_text="Required PDFs count towards student learning progress.",
    )

    content_version = models.PositiveIntegerField(
        default=1,
        help_text="Version of the actual PDF learning material.",
    )

    # --------------------------------------------------------
    # ORIGINAL CREATOR
    # --------------------------------------------------------

    created_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_pdfs_created_as_admin",
    )

    created_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_pdfs_created_as_teacher",
    )

    # --------------------------------------------------------
    # LAST UPDATER
    # --------------------------------------------------------

    updated_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_pdfs_updated_as_admin",
    )

    updated_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_pdfs_updated_as_teacher",
    )

    # --------------------------------------------------------
    # TIMESTAMPS
    # --------------------------------------------------------

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "pdf_order",
            "pk",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "chapter",
                    "pdf_name",
                ],
                name="unique_pdf_name_per_chapter",
            ),
        ]

    def __str__(self):
        return self.pdf_name


# ============================================================
# PDF CHANGE / TIMELINE
# ============================================================


class PDFChangeLog(models.Model):

    ACTION_CHOICES = [
        ("created", "Created"),
        ("updated", "Updated"),
        ("order_changed", "Order Changed"),
    ]

    pdf = models.ForeignKey(
        ChapterPDF,
        on_delete=models.CASCADE,
        related_name="change_logs",
    )

    # --------------------------------------------------------
    # LIVE ACTOR REFERENCES
    # --------------------------------------------------------

    changed_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pdf_changes_as_admin",
    )

    changed_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pdf_changes_as_teacher",
    )

    # --------------------------------------------------------
    # IMMUTABLE ACTOR SNAPSHOT
    # --------------------------------------------------------

    changed_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    changed_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    # --------------------------------------------------------
    # CHANGE INFORMATION
    # --------------------------------------------------------

    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES,
    )

    field_name = models.CharField(
        max_length=100,
        blank=True,
    )

    old_value = models.TextField(
        blank=True,
    )

    new_value = models.TextField(
        blank=True,
    )

    change_summary = models.TextField(
        blank=True,
    )

    changed_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = [
            "-changed_at",
            "-id",
        ]

        indexes = [
            models.Index(
                fields=[
                    "pdf",
                    "changed_at",
                ]
            ),
        ]

    def save(self, *args, **kwargs):
        """
        Save the actor's name and role as a permanent snapshot.
        """

        if not self.changed_by_name or not self.changed_by_role:

            name, role = get_actor_snapshot(
                admin=self.changed_by_admin,
                teacher=self.changed_by_teacher,
            )

            if name:
                self.changed_by_name = name

            if role:
                self.changed_by_role = role

        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.pdf.pdf_name} - "
            f"{self.get_action_display()}"
        )

# ============================================================
# CHAPTER QUIZ
# ============================================================

class ChapterQuiz(models.Model):

    STATUS_CHOICES = STATUS_CHOICES

    chapter = models.ForeignKey(
        CourseChapter,
        on_delete=models.CASCADE,
        related_name="quizzes",
    )

    quiz_name = models.CharField(
        max_length=100,
    )

    quiz_description = models.CharField(
        max_length=250,
    )

    quiz_order = models.PositiveIntegerField(
        default=1,
    )

    # --------------------------------------------------------
    # QUIZ SETTINGS
    # --------------------------------------------------------

    maximum_attempts = models.PositiveIntegerField(
        default=1,
    )

    answering_time = models.PositiveIntegerField(
        default=30,
        help_text="Maximum time allowed for one quiz attempt, in minutes.",
    )

    marks_per_question = models.PositiveIntegerField(
        default=1,
        help_text="Marks awarded for each question in this quiz.",
    )

    status = models.CharField(
        max_length=15,
        choices=STATUS_CHOICES,
        default="draft",
    )

    # --------------------------------------------------------
    # LEARNING PROGRESS SETTINGS
    # --------------------------------------------------------

    is_required = models.BooleanField(
        default=True,
        help_text="Required quizzes count towards student learning progress.",
    )

    content_version = models.PositiveIntegerField(
        default=1,
        help_text="Version of the quiz learning content.",
    )

    # --------------------------------------------------------
    # ORIGINAL CREATOR
    # --------------------------------------------------------

    created_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_quizzes_created_as_admin",
    )

    created_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_quizzes_created_as_teacher",
    )

    # --------------------------------------------------------
    # LAST UPDATER
    # --------------------------------------------------------

    updated_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_quizzes_updated_as_admin",
    )

    updated_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="course_quizzes_updated_as_teacher",
    )

    # --------------------------------------------------------
    # TIMESTAMPS
    # --------------------------------------------------------

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    # --------------------------------------------------------
    # META
    # --------------------------------------------------------

    class Meta:
        ordering = [
            "quiz_order",
            "pk",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "chapter",
                    "quiz_name",
                ],
                name="unique_quiz_name_per_chapter",
            ),
        ]

    # --------------------------------------------------------
    # TOTAL MARKS
    # --------------------------------------------------------

    @property
    def total_marks(self):
        return self.questions.count() * self.marks_per_question

    # --------------------------------------------------------
    # STRING
    # --------------------------------------------------------

    def __str__(self):
        return self.quiz_name
    
# ============================================================
# QUIZ QUESTION
# ============================================================


class QuizQuestion(models.Model):

    quiz = models.ForeignKey(
        ChapterQuiz,
        on_delete=models.CASCADE,
        related_name="questions",
    )

    question_text = models.TextField()

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "pk",
        ]

    def __str__(self):
        return self.question_text[:80]
    
# ============================================================
# QUIZ OPTION
# ============================================================


class QuizOption(models.Model):

    OPTION_LABELS = [
        ("A", "Option A"),
        ("B", "Option B"),
        ("C", "Option C"),
        ("D", "Option D"),
    ]

    question = models.ForeignKey(
        QuizQuestion,
        on_delete=models.CASCADE,
        related_name="options",
    )

    option_label = models.CharField(
        max_length=1,
        choices=OPTION_LABELS,
    )

    option_text = models.CharField(
        max_length=250,
    )

    is_correct = models.BooleanField(
        default=False,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "option_label",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "question",
                    "option_label",
                ],
                name="unique_quiz_question_option_label",
            ),
        ]

    def __str__(self):
        return (
            f"{self.question} - "
            f"{self.option_label}"
        )


# ============================================================
# QUIZ CHANGE / TIMELINE
# ============================================================


class QuizChangeLog(models.Model):

    ACTION_CHOICES = [
        ("created", "Created"),
        ("updated", "Updated"),
        ("order_changed", "Order Changed"),
        ("question_added", "Question Added"),
        ("question_updated", "Question Updated"),
        ("question_deleted", "Question Deleted"),
        ("option_added", "Option Added"),
        ("option_updated", "Option Updated"),
        ("option_deleted", "Option Deleted"),
        ("correct_answer_changed", "Correct Answer Changed"),
    ]

    quiz = models.ForeignKey(
        ChapterQuiz,
        on_delete=models.CASCADE,
        related_name="change_logs",
    )

    # --------------------------------------------------------
    # LIVE ACTOR REFERENCES
    # --------------------------------------------------------

    changed_by_admin = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="quiz_changes_as_admin",
    )

    changed_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="quiz_changes_as_teacher",
    )

    # --------------------------------------------------------
    # IMMUTABLE ACTOR SNAPSHOT
    # --------------------------------------------------------

    changed_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    changed_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    # --------------------------------------------------------
    # CHANGE INFORMATION
    # --------------------------------------------------------

    action = models.CharField(
        max_length=40,
        choices=ACTION_CHOICES,
    )

    field_name = models.CharField(
        max_length=100,
        blank=True,
    )

    old_value = models.TextField(
        blank=True,
    )

    new_value = models.TextField(
        blank=True,
    )

    change_summary = models.TextField(
        blank=True,
    )

    changed_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = [
            "-changed_at",
            "-id",
        ]

        indexes = [
            models.Index(
                fields=[
                    "quiz",
                    "changed_at",
                ]
            ),
        ]

    def save(self, *args, **kwargs):
        """
        Save the actor's name and role as a permanent snapshot.
        """

        if not self.changed_by_name or not self.changed_by_role:

            name, role = get_actor_snapshot(
                admin=self.changed_by_admin,
                teacher=self.changed_by_teacher,
            )

            if name:
                self.changed_by_name = name

            if role:
                self.changed_by_role = role

        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.quiz.quiz_name} - "
            f"{self.get_action_display()}"
        )


# ============================================================
# COMMON DELETION AUDIT
# ============================================================


class DeletionAudit(models.Model):

    """
    Common read-only deletion history for:

        Chapter
        Video
        PDF
        Quiz

    This model does not use a ForeignKey to the deleted content
    because the original object may no longer exist.
    """

    CONTENT_TYPE_CHOICES = [
        ("chapter", "Chapter"),
        ("video", "Video"),
        ("pdf", "PDF"),
        ("quiz", "Quiz"),
    ]

    # Human-readable reference ID, e.g. DEL-ED234S2.
    # Nullable initially so existing audit records can be backfilled safely.
    deletion_id = models.CharField(
        max_length=11,
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )

    content_type = models.CharField(
        max_length=20,
        choices=CONTENT_TYPE_CHOICES,
    )

    object_id = models.PositiveBigIntegerField()

    content_name = models.CharField(
        max_length=100,
    )

    batch_name = models.CharField(
        max_length=255,
        blank=True,
    )

    subject_name = models.CharField(
        max_length=255,
        blank=True,
    )

    chapter_name = models.CharField(
        max_length=100,
        blank=True,
    )

    # ========================================================
    # ORIGINAL CREATOR
    # ========================================================

    created_by_admin = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_deletion_audits_created_as_admin",
    )

    created_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_deletion_audits_created_as_teacher",
    )

    original_created_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    
    created_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    created_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    # ========================================================
    # TEACHER DELETE REQUEST
    # ========================================================

    requested_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_deletion_requests",
    )

    requested_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    request_reason = models.TextField(
        blank=True,
    )

    requested_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    requested_by_role = models.CharField(
        max_length=50,
        blank=True,
    )
    # ========================================================
    # ADMIN DECISION
    # ========================================================

    ADMIN_DECISION_CHOICES = [
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]

    admin_decision = models.CharField(
        max_length=20,
        choices=ADMIN_DECISION_CHOICES,
        blank=True,
    )

    decision_by_admin = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_deletion_decisions",
    )

    decision_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    admin_response = models.TextField(
        blank=True,
    )
    
    decision_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    decision_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    # ========================================================
    # DIRECT ADMIN DELETE
    # ========================================================

    deleted_by_admin = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_direct_deletions",
    )

    admin_delete_reason = models.TextField(
        blank=True,
    )
    
    deleted_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    deleted_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    # ========================================================
    # DELETE METHOD
    # ========================================================

    DELETION_METHOD_CHOICES = [
        ("admin_direct", "Admin Direct Delete"),
        (
            "teacher_request_approved",
            "Teacher Request Approved",
        ),
    ]

    deletion_method = models.CharField(
        max_length=40,
        choices=DELETION_METHOD_CHOICES,
        blank=True,
    )

    # ========================================================
    # AUDIT STATUS
    # ========================================================

    AUDIT_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
        ("deleted", "Deleted"),
        ("withdrawn", "Withdrawn"),
    ]

    status = models.CharField(
        max_length=20,
        choices=AUDIT_STATUS_CHOICES,
        default="pending",
    )

    # ========================================================
    # ACTUAL DELETION TIME
    # ========================================================

    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # ========================================================
    # TEACHER REQUEST WITHDRAWAL
    # ========================================================

    withdrawn_by_teacher = models.ForeignKey(
        Teacher,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="withdrawn_content_deletion_requests",
    )

    withdrawn_by_name = models.CharField(
        max_length=255,
        blank=True,
    )

    withdrawn_by_role = models.CharField(
        max_length=50,
        blank=True,
    )

    withdrawn_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # ========================================================
    # CONTENT SNAPSHOT
    # ========================================================

    snapshot = models.JSONField(
        default=dict,
        blank=True,
    )

    # ========================================================
    # AUDIT CREATED TIME
    # ========================================================

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    # ========================================================
    # META
    # ========================================================

    class Meta:
        ordering = [
            "-created_at",
            "-id",
        ]

        indexes = [
            models.Index(
                fields=[
                    "content_type",
                    "object_id",
                ]
            ),
            models.Index(
                fields=[
                    "status",
                    "created_at",
                ]
            ),
            models.Index(
                fields=[
                    "deletion_method",
                    "created_at",
                ]
            ),
            models.Index(
                fields=[
                    "admin_decision",
                    "created_at",
                ]
            ),
        ]

    def save(self, *args, **kwargs):
        """Generate a permanent unique DEL-XXXXXXX reference when needed."""

        if self.deletion_id:
            return super().save(*args, **kwargs)

        alphabet = string.ascii_uppercase + string.digits

        for _ in range(100):
            candidate = "DEL-" + "".join(
                secrets.choice(alphabet) for _ in range(7)
            )

            if type(self).objects.filter(deletion_id=candidate).exists():
                continue

            self.deletion_id = candidate

            save_kwargs = dict(kwargs)
            update_fields = save_kwargs.get("update_fields")
            if update_fields is not None:
                save_kwargs["update_fields"] = set(update_fields) | {"deletion_id"}

            try:
                # A savepoint makes collision retries safe inside outer transactions.
                with transaction.atomic():
                    return super().save(*args, **save_kwargs)
            except IntegrityError:
                if type(self).objects.filter(deletion_id=candidate).exists():
                    self.deletion_id = None
                    continue
                raise

        raise RuntimeError(
            "Could not generate a unique deletion reference after 100 attempts."
        )

    def __str__(self):
        return (
            f"{self.deletion_id or self.pk} - "
            f"{self.get_content_type_display()} - "
            f"{self.content_name} - "
            f"{self.get_status_display()}"
        )

# ============================================================
# CLOUDINARY DELETION CLEANUP QUEUE
# ============================================================

class CloudinaryDeletionTask(models.Model):
    """Durable retry record for a Cloudinary asset awaiting deletion."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("failed", "Failed"),
        ("completed", "Completed"),
    ]

    public_id = models.CharField(max_length=500)
    resource_type = models.CharField(max_length=20)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True
    )
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["public_id", "resource_type"],
                name="unique_cloudinary_deletion_task_asset",
            )
        ]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"{self.public_id} ({self.resource_type}) - {self.status}"