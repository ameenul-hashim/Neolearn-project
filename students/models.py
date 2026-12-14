from django.conf import settings
from django.db import models
from django.db.models import Q

from django.contrib.auth.models import User

from admins.models import Batch
from courses.models import ChapterQuiz, QuizQuestion,ChapterVideo, ChapterPDF



# ============================================================
# STUDENT PROFILE
# ============================================================

class StudentProfile(models.Model):

    class Gender(models.TextChoices):
        FEMALE = "female", "Female"
        MALE = "male", "Male"
        OTHER = "other", "Other"
        PREFER_NOT_TO_SAY = "prefer_not_to_say", "Prefer not to say"

    class StudyWorkStatus(models.TextChoices):
        STUDYING = "studying", "Studying"
        WORKING = "working", "Working"
        BOTH = "both", "Studying and Working"
        OTHER = "other", "Other"

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
    )

    neo_student_id = models.CharField(
        max_length=15,
        unique=True,
        editable=False,
        db_index=True,
    )

    # Existing platform avatar. Keep this separate from identity_photo.
    profile_image = models.URLField(
        blank=True,
        null=True,
    )

    cloudinary_public_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    bio = models.TextField(
        blank=True,
    )

    # Existing primary contact number used by Settings.
    phone = models.CharField(
        max_length=10,
        blank=True,
    )

    # --------------------------------------------------------
    # MY PROFILE - PERSONAL INFORMATION
    # Full name and email remain on the linked Django User.
    # --------------------------------------------------------

    alternate_phone = models.CharField(
        max_length=20,
        blank=True,
        default="",
    )

    gender = models.CharField(
        max_length=20,
        choices=Gender.choices,
        blank=True,
        default="",
    )

    date_of_birth = models.DateField(
        null=True,
        blank=True,
    )

    # Separate identification photo. Never use the avatar fields for this.
    identity_photo = models.URLField(
        blank=True,
        default="",
    )

    identity_photo_public_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    # --------------------------------------------------------
    # MY PROFILE - PARENT / GUARDIAN
    # These fields intentionally have no uniqueness constraints.
    # Siblings may share guardian phone numbers and email addresses.
    # --------------------------------------------------------

    guardian_full_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    guardian_relationship = models.CharField(
        max_length=50,
        blank=True,
        default="",
    )

    guardian_phone = models.CharField(
        max_length=20,
        blank=True,
        default="",
    )

    guardian_alternate_phone = models.CharField(
        max_length=20,
        blank=True,
        default="",
    )

    guardian_email = models.EmailField(
        blank=True,
        default="",
    )

    # --------------------------------------------------------
    # MY PROFILE - STUDY / WORK
    # Keep learner details flexible; do not bind them to one exam.
    # --------------------------------------------------------

    study_work_status = models.CharField(
        max_length=20,
        choices=StudyWorkStatus.choices,
        blank=True,
        default="",
    )

    institution_or_workplace = models.CharField(
        max_length=200,
        blank=True,
        default="",
    )

    education_qualification = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    course_or_field = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    # --------------------------------------------------------
    # MY PROFILE - POSTAL ADDRESS
    # --------------------------------------------------------

    address_house_street = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    address_locality = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    address_city = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    address_district = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    address_state = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    address_pin_code = models.CharField(
        max_length=12,
        blank=True,
        default="",
    )

    address_country = models.CharField(
        max_length=100,
        blank=True,
        default="India",
    )

    # --------------------------------------------------------
    # MY PROFILE - OPTIONAL LEARNING INTERESTS
    # JSON list supports multiple exams/courses without a fixed taxonomy.
    # --------------------------------------------------------

    learning_goals = models.TextField(
        blank=True,
        default="",
    )

    interested_exams_courses = models.JSONField(
        default=list,
        blank=True,
    )

    # Set permanently to True after the first successful completion.
    # Editing profile details later must not reset this flag.
    profile_completed = models.BooleanField(
        default=False,
        db_index=True,
    )

    profile_completed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    joined_at = models.DateTimeField(
        auto_now_add=True,
    )

    def __str__(self):
        return self.user.username


# ============================================================
# STUDENT WISHLIST
# ============================================================

class StudentWishlist(models.Model):

    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="wishlists",
    )

    batch = models.ForeignKey(
        Batch,
        on_delete=models.CASCADE,
        related_name="wishlisted_by",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        db_table = "student_wishlist"
        ordering = ["-created_at"]

        constraints = [
            models.UniqueConstraint(
                fields=["student", "batch"],
                name="unique_student_batch_wishlist",
            ),
        ]

    def __str__(self):
        return (
            f"{self.student.username} "
            f"❤️ {self.batch.batch_name}"
        )


# ============================================================
# STUDENT CART
# ============================================================

class Cart(models.Model):

    student = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="cart",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        db_table = "student_cart"

    def __str__(self):
        return f"Cart - {self.student.username}"

    @property
    def item_count(self):
        return self.items.count()

    @property
    def subtotal(self):
        return sum(
            item.batch.final_price
            for item in self.items.select_related("batch")
        )


# ============================================================
# CART ITEM
# ============================================================

class CartItem(models.Model):

    cart = models.ForeignKey(
        Cart,
        on_delete=models.CASCADE,
        related_name="items",
    )

    batch = models.ForeignKey(
        Batch,
        on_delete=models.CASCADE,
        related_name="cart_items",
    )

    added_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        db_table = "student_cart_item"
        ordering = ["-added_at"]

        constraints = [
            models.UniqueConstraint(
                fields=["cart", "batch"],
                name="unique_cart_batch",
            ),
        ]

    def __str__(self):
        return (
            f"{self.cart.student.username} - "
            f"{self.batch.batch_name}"
        )


# ============================================================
# CART COUPON
# ============================================================

class CartCoupon(models.Model):

    cart = models.ForeignKey(
        Cart,
        on_delete=models.CASCADE,
        related_name="cart_coupons",
    )

    coupon = models.ForeignKey(
        "admins.Coupon",
        on_delete=models.CASCADE,
        related_name="cart_applications",
    )

    # Batch-specific coupons identify the exact batch.
    # Checkout-level coupons can leave batch empty.
    batch = models.ForeignKey(
        Batch,
        on_delete=models.CASCADE,
        related_name="cart_coupon_applications",
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        db_table = "student_cart_coupon"
        ordering = ["-created_at"]

        constraints = [
            models.UniqueConstraint(
                fields=["cart", "coupon"],
                name="unique_cart_coupon",
            ),
            models.UniqueConstraint(
                fields=["cart", "batch"],
                condition=Q(batch__isnull=False),
                name="unique_cart_coupon_batch",
            ),
        ]

    def __str__(self):
        return (
            f"{self.cart.student.username} - "
            f"{self.coupon.code}"
        )


# ============================================================
# QUIZ ATTEMPT
# ============================================================

class QuizAttempt(models.Model):

    class Status(models.TextChoices):

        IN_PROGRESS = (
            "in_progress",
            "In Progress",
        )

        SUBMITTED = (
            "submitted",
            "Submitted",
        )

        TIMED_OUT = (
            "timed_out",
            "Timed Out",
        )

    # --------------------------------------------------------
    # STUDENT AND QUIZ
    # --------------------------------------------------------

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="quiz_attempts",
    )

    # Preserve the attempt if a quiz is deleted.
    # The original quiz title is stored separately.
    quiz = models.ForeignKey(
        ChapterQuiz,
        on_delete=models.SET_NULL,
        related_name="student_attempts",
        null=True,
        blank=True,
    )

    quiz_title_snapshot = models.CharField(
        max_length=100,
    )

    # Version of the quiz learning content when this attempt began.
    # This preserves the relationship between an attempt and the
    # exact quiz version the student answered.
    quiz_content_version_snapshot = models.PositiveIntegerField(
        default=1,
    )

    # --------------------------------------------------------
    # ATTEMPT NUMBER AND STATUS
    # --------------------------------------------------------

    attempt_number = models.PositiveIntegerField()

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS,
        db_index=True,
    )

    # --------------------------------------------------------
    # QUIZ SETTINGS SNAPSHOT
    # --------------------------------------------------------

    answering_time_minutes_snapshot = (
        models.PositiveIntegerField()
    )

    maximum_attempts_snapshot = (
        models.PositiveIntegerField()
    )

    marks_per_question_snapshot = (
        models.PositiveIntegerField()
    )

    maximum_marks = models.PositiveIntegerField(
        default=0,
    )

    # --------------------------------------------------------
    # TIMING
    # --------------------------------------------------------

    started_at = models.DateTimeField(
        auto_now_add=True,
    )

    expires_at = models.DateTimeField()

    submitted_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # --------------------------------------------------------
    # RESULT
    # --------------------------------------------------------

    score = models.PositiveIntegerField(
        default=0,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    # --------------------------------------------------------
    # DATABASE RULES
    # --------------------------------------------------------

    class Meta:

        db_table = "student_quiz_attempt"

        ordering = [
            "-started_at",
            "-id",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "student",
                    "quiz",
                    "attempt_number",
                ],
                condition=Q(quiz__isnull=False),
                name="unique_student_quiz_attempt_number",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "student",
                    "status",
                ],
                name="stu_quiz_attempt_status_idx",
            ),
            models.Index(
                fields=[
                    "quiz",
                    "status",
                ],
                name="quiz_attempt_status_idx",
            ),
        ]

    def __str__(self):

        return (
            f"{self.student.username} - "
            f"{self.quiz_title_snapshot} - "
            f"Attempt {self.attempt_number}"
        )


# ============================================================
# QUIZ ATTEMPT ANSWER
# ============================================================

class QuizAttemptAnswer(models.Model):

    # --------------------------------------------------------
    # ATTEMPT
    # --------------------------------------------------------

    attempt = models.ForeignKey(
        QuizAttempt,
        on_delete=models.CASCADE,
        related_name="answers",
    )

    # Retain answer history if the original question is deleted.
    question = models.ForeignKey(
        QuizQuestion,
        on_delete=models.SET_NULL,
        related_name="student_attempt_answers",
        null=True,
        blank=True,
    )

    # Original question ID stored as a string.
    # This remains available if the question is deleted.
    question_snapshot_key = models.CharField(
        max_length=64,
    )

    # --------------------------------------------------------
    # QUESTION SNAPSHOT
    # --------------------------------------------------------

    question_text_snapshot = models.TextField()

    # Example:
    # [
    #     {"label": "A", "text": "Option one"},
    #     {"label": "B", "text": "Option two"},
    #     {"label": "C", "text": "Option three"},
    #     {"label": "D", "text": "Option four"}
    # ]
    #
    # The options are captured when the attempt begins.
    options_snapshot = models.JSONField(
        default=list,
    )

    # Stored privately for server-side scoring.
    # Never expose this field to the student during the quiz.
    correct_option_label_snapshot = models.CharField(
        max_length=1,
    )

    # --------------------------------------------------------
    # STUDENT ANSWER
    # --------------------------------------------------------

    selected_option_label = models.CharField(
        max_length=1,
        blank=True,
        default="",
    )

    selected_option_text_snapshot = models.TextField(
        blank=True,
        default="",
    )

    answered_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # --------------------------------------------------------
    # MARKING
    # --------------------------------------------------------

    is_correct = models.BooleanField(
        null=True,
        blank=True,
    )

    marks_awarded = models.PositiveIntegerField(
        default=0,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    # --------------------------------------------------------
    # DATABASE RULES
    # --------------------------------------------------------

    class Meta:

        db_table = "student_quiz_attempt_answer"

        ordering = [
            "id",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "attempt",
                    "question_snapshot_key",
                ],
                name="unique_attempt_question_snapshot",
            ),
        ]

    def __str__(self):

        return (
            f"Attempt {self.attempt_id} - "
            f"Question {self.question_snapshot_key}"
        )
        
# ============================================================
# STUDENT VIDEO LEARNING PROGRESS
# ============================================================

class StudentVideoProgress(models.Model):

    class Status(models.TextChoices):
        NOT_STARTED = "not_started", "Not Started"
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="video_learning_progress",
    )

    # SET_NULL preserves the record if a video is deleted.
    video = models.ForeignKey(
        ChapterVideo,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_progress_records",
    )

    # Historical content information.
    video_name_snapshot = models.CharField(max_length=100)
    chapter_id_snapshot = models.PositiveBigIntegerField(
        null=True,
        blank=True,
    )
    chapter_name_snapshot = models.CharField(
        max_length=100,
        blank=True,
    )

    # Incremented when the actual uploaded video file is replaced.
    content_version = models.PositiveIntegerField(default=1)

    # Video duration snapshot in seconds.
    duration_seconds = models.PositiveIntegerField(default=0)

    # Playback tracking.
    last_position_seconds = models.PositiveIntegerField(default=0)
    watched_seconds = models.PositiveIntegerField(default=0)

    # Watched intervals, maintained by the playback service.
    # Example: [{"start": 0, "end": 30}, {"start": 30, "end": 60}]
    watched_intervals = models.JSONField(
        default=list,
        blank=True,
    )

    progress_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NOT_STARTED,
        db_index=True,
    )

    first_watched_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    last_watched_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    completed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "student_video_progress"

        ordering = ["-last_watched_at", "-id"]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "student",
                    "video",
                    "content_version",
                ],
                condition=Q(video__isnull=False),
                name="unique_student_video_version_progress",
            ),
        ]

        indexes = [
            models.Index(
                fields=["student", "status"],
                name="stu_video_progress_status_idx",
            ),
            models.Index(
                fields=["video", "status"],
                name="video_progress_status_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.student.username} - "
            f"{self.video_name_snapshot} - "
            f"{self.progress_percentage}%"
        )

# ============================================================
# STUDENT PDF LEARNING PROGRESS
# ============================================================

class StudentPDFProgress(models.Model):

    class Status(models.TextChoices):
        NOT_OPENED = "not_opened", "Not Opened"
        OPENED = "opened", "Opened"
        COMPLETED = "completed", "Completed"

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pdf_learning_progress",
    )

    pdf = models.ForeignKey(
        ChapterPDF,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_progress_records",
    )

    pdf_name_snapshot = models.CharField(max_length=100)

    chapter_id_snapshot = models.PositiveBigIntegerField(
        null=True,
        blank=True,
    )

    chapter_name_snapshot = models.CharField(
        max_length=100,
        blank=True,
    )

    # Version of the actual PDF file. Incremented when the PDF
    # material is replaced, not when its title or description changes.
    content_version = models.PositiveIntegerField(
        default=1,
    )

    # Page-count snapshot for this PDF version.
    total_pages = models.PositiveIntegerField(
        default=0,
    )

    # Unique page numbers viewed by the student, e.g. [1, 2, 3].
    # The tracking service must validate and deduplicate these values.
    viewed_pages = models.JSONField(
        default=list,
        blank=True,
    )

    # Last page reached by the student; 0 means not yet opened.
    last_viewed_page = models.PositiveIntegerField(
        default=0,
    )

    progress_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NOT_OPENED,
        db_index=True,
    )

    first_opened_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    last_opened_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    completed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "student_pdf_progress"

        constraints = [
            models.UniqueConstraint(
                fields=["student", "pdf", "content_version"],
                condition=Q(pdf__isnull=False),
                name="unique_student_pdf_version_progress",
            ),
        ]

        indexes = [
            models.Index(
                fields=["student", "status"],
                name="stu_pdf_progress_status_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.student.username} - "
            f"{self.pdf_name_snapshot}"
        )