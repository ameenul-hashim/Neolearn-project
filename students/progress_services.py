"""
NeoLearner - Student Learning Progress Services

Single source of truth for:
    1. Video completion
    2. PDF completion
    3. Quiz completion
    4. Chapter progress
    5. Subject progress
    6. Batch progress
    7. Overall student progress

Course completion (chapter/subject/batch percentages) uses published, required content.
Dashboard activity totals use ALL published content, including optional content.
Draft and disabled content are excluded. Activity is based on saved records.
"""

from decimal import Decimal, ROUND_HALF_UP

from admins.models import BatchStudentAccess, Subject
from courses.models import (
    CourseChapter,
    ChapterVideo,
    ChapterPDF,
    ChapterQuiz,
)
from orders.models import StudentBatchPurchase

from .models import (
    StudentVideoProgress,
    StudentPDFProgress,
    QuizAttempt,
)


# ============================================================
# PROGRESS SETTINGS
# ============================================================

VIDEO_COMPLETION_PERCENTAGE = Decimal("90.00")
QUIZ_PASS_PERCENTAGE = Decimal("60.00")

PUBLISHED_STATUS = "published"


# ============================================================
# COMMON NUMBER HELPERS
# ============================================================

def _safe_int(value, default=0):
    """
    Convert a value to a non-negative integer safely.
    """
    try:
        result = int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return default

    return max(result, 0)


def _percentage(completed, total):
    """
    Calculate a percentage.

    None means there is no eligible required content.
    We deliberately do not return 100 for an empty denominator.
    """
    total = _safe_int(total)
    completed = _safe_int(completed)

    if total == 0:
        return None

    completed = min(completed, total)

    result = (
        Decimal(completed)
        / Decimal(total)
        * Decimal("100")
    )

    return float(
        result.quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
    )


def _progress_status(completed, total):
    """
    Return a consistent progress state.
    """
    total = _safe_int(total)
    completed = _safe_int(completed)

    if total == 0:
        return "no_required_content"

    if completed >= total:
        return "completed"

    if completed > 0:
        return "in_progress"

    return "not_started"


def _build_progress_summary(completed, total):
    """
    Shared summary structure used at every hierarchy level.
    """
    total = _safe_int(total)
    completed = min(_safe_int(completed), total)
    remaining = max(total - completed, 0)

    return {
        "required_total": total,
        "completed_total": completed,
        "remaining_total": remaining,
        "progress_percentage": _percentage(
            completed,
            total,
        ),
        "progress_status": _progress_status(
            completed,
            total,
        ),
        "is_complete": (
            total > 0 and completed == total
        ),
        "has_required_content": total > 0,
    }


# ============================================================
# VIDEO - UNIQUE WATCHED INTERVAL CALCULATION
# ============================================================

def calculate_unique_watched_seconds(
    watched_intervals,
    duration_seconds,
):
    """
    Calculate unique watched seconds by merging overlapping intervals.

    Example:
        [0, 30]
        [20, 50]
        [40, 70]

    Unique coverage = 70 seconds, not 90 seconds.

    Invalid intervals are ignored.
    Intervals are restricted to the saved video duration.
    """

    duration = _safe_int(duration_seconds)

    if duration <= 0:
        return 0

    if not isinstance(watched_intervals, list):
        return 0

    valid_intervals = []

    for interval in watched_intervals:

        if not isinstance(interval, dict):
            continue

        start = interval.get("start")
        end = interval.get("end")

        try:
            start = float(start)
            end = float(end)
        except (TypeError, ValueError, OverflowError):
            continue

        if start < 0 or end <= start:
            continue

        start = max(0.0, min(start, float(duration)))
        end = max(0.0, min(end, float(duration)))

        if end <= start:
            continue

        valid_intervals.append((start, end))

    if not valid_intervals:
        return 0

    valid_intervals.sort(key=lambda item: item[0])

    merged_seconds = 0.0
    current_start = None
    current_end = None

    for start, end in valid_intervals:

        if current_start is None:
            current_start = start
            current_end = end
            continue

        if start <= current_end:
            current_end = max(current_end, end)
        else:
            merged_seconds += current_end - current_start
            current_start = start
            current_end = end

    if current_start is not None:
        merged_seconds += current_end - current_start

    return min(
        int(merged_seconds),
        duration,
    )


def calculate_video_progress(video_progress):
    """
    Calculate one video activity record.

    Completion is based on unique interval coverage.
    Stored status and percentage are not blindly trusted.
    """

    if video_progress is None:
        return {
            "watched_seconds": 0,
            "duration_seconds": 0,
            "progress_percentage": 0.0,
            "is_completed": False,
            "status": "not_started",
        }

    duration = _safe_int(
        video_progress.duration_seconds
    )

    watched = calculate_unique_watched_seconds(
        video_progress.watched_intervals,
        duration,
    )

    percentage = _percentage(
        watched,
        duration,
    )

    percentage = percentage if percentage is not None else 0.0

    # Require at least 90% unique watched coverage.
    # Compare integer values so display rounding cannot mark a video complete early.
    is_completed = (
        duration > 0
        and watched * 100 >= duration * int(VIDEO_COMPLETION_PERCENTAGE)
    )

    if is_completed:
        status = "completed"
    elif watched > 0:
        status = "in_progress"
    else:
        status = "not_started"

    return {
        "watched_seconds": watched,
        "duration_seconds": duration,
        "progress_percentage": percentage,
        "is_completed": is_completed,
        "status": status,
    }


# ============================================================
# PDF - PAGE COMPLETION CALCULATION
# ============================================================

def calculate_pdf_progress(pdf_progress):
    """
    A PDF is complete as soon as the student opens it.

    Page counts, viewed-page arrays, and reading duration are intentionally
    not used. The first_opened_at timestamp is the completion event.
    """
    if pdf_progress is None:
        return {
            "total_pages": 0,
            "viewed_page_count": 0,
            "progress_percentage": 0.0,
            "is_completed": False,
            "status": "not_opened",
        }

    is_completed = bool(pdf_progress.first_opened_at)

    return {
        # Retain the legacy response keys so chapter/subject/batch aggregation
        # and existing callers continue to work without page tracking.
        "total_pages": 0,
        "viewed_page_count": 0,
        "progress_percentage": 100.0 if is_completed else 0.0,
        "is_completed": is_completed,
        "status": "completed" if is_completed else "not_opened",
    }

# ============================================================
# QUIZ - SCORE AND PASS CALCULATION
# ============================================================

def calculate_quiz_attempt_percentage(attempt):
    """
    Calculate one submitted quiz attempt's score percentage.
    """

    maximum_marks = _safe_int(
        attempt.maximum_marks
    )

    score = _safe_int(
        attempt.score
    )

    if maximum_marks <= 0:
        return 0.0

    score = min(score, maximum_marks)

    result = (
        Decimal(score)
        / Decimal(maximum_marks)
        * Decimal("100")
    )

    return float(
        result.quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
    )


def quiz_attempt_is_passed(attempt):
    """
    Only a submitted attempt scoring at least 60% passes.

    In-progress and timed-out attempts never pass.
    """

    return (
        attempt.status == QuizAttempt.Status.SUBMITTED
        and calculate_quiz_attempt_percentage(attempt)
        >= float(QUIZ_PASS_PERCENTAGE)
    )


# ============================================================
# CONTENT QUERY HELPERS
# ============================================================

def get_published_required_videos(chapter):
    return ChapterVideo.objects.filter(
        chapter=chapter,
        status=PUBLISHED_STATUS,
        is_required=True,
    ).order_by(
        "video_order",
        "pk",
    )


def get_published_required_pdfs(chapter):
    return ChapterPDF.objects.filter(
        chapter=chapter,
        status=PUBLISHED_STATUS,
        is_required=True,
    ).order_by(
        "pdf_order",
        "pk",
    )


def get_published_required_quizzes(chapter):
    return ChapterQuiz.objects.filter(
        chapter=chapter,
        status=PUBLISHED_STATUS,
        is_required=True,
    ).order_by(
        "quiz_order",
        "pk",
    )


# ============================================================
# CHAPTER PROGRESS
# ============================================================

def get_chapter_progress(student, chapter):
    """
    Calculate one chapter using only published, required content.

    Returns:
        Video, PDF and quiz rows.
        Required count.
        Completed count.
        Remaining count.
        Chapter percentage.
    """

    videos = list(
        get_published_required_videos(chapter)
    )

    pdfs = list(
        get_published_required_pdfs(chapter)
    )

    quizzes = list(
        get_published_required_quizzes(chapter)
    )

    video_ids = [video.pk for video in videos]
    pdf_ids = [pdf.pk for pdf in pdfs]
    quiz_ids = [quiz.pk for quiz in quizzes]

    # --------------------------------------------------------
    # VIDEO ACTIVITY - CURRENT CONTENT VERSION ONLY
    # --------------------------------------------------------

    video_progress_map = {}

    if video_ids:

        records = StudentVideoProgress.objects.filter(
            student=student,
            video_id__in=video_ids,
        ).only(
            "video_id",
            "content_version",
            "duration_seconds",
            "watched_intervals",
            "status",
            "progress_percentage",
        )

        video_progress_map = {
            (record.video_id, record.content_version): record
            for record in records
        }

    video_rows = []
    completed_video_ids = set()

    for video in videos:

        activity = video_progress_map.get(
            (video.pk, video.content_version)
        )

        result = calculate_video_progress(activity)

        if result["is_completed"]:
            completed_video_ids.add(video.pk)

        video_rows.append({
            "content": video,
            "video": video,
            "activity": activity,
            **result,
        })

    # --------------------------------------------------------
    # PDF ACTIVITY - CURRENT CONTENT VERSION ONLY
    # --------------------------------------------------------

    pdf_progress_map = {}

    if pdf_ids:

        records = StudentPDFProgress.objects.filter(
            student=student,
            pdf_id__in=pdf_ids,
        ).only(
            "pdf_id",
            "content_version",
            "total_pages",
            "viewed_pages",
            "status",
            "progress_percentage",
            "first_opened_at",
        )

        pdf_progress_map = {
            (record.pdf_id, record.content_version): record
            for record in records
        }

    pdf_rows = []
    completed_pdf_ids = set()

    for pdf in pdfs:

        activity = pdf_progress_map.get(
            (pdf.pk, pdf.content_version)
        )

        result = calculate_pdf_progress(activity)

        if result["is_completed"]:
            completed_pdf_ids.add(pdf.pk)

        pdf_rows.append({
            "content": pdf,
            "pdf": pdf,
            "activity": activity,
            **result,
        })

    # --------------------------------------------------------
    # QUIZ ACTIVITY - CURRENT CONTENT VERSION ONLY
    # --------------------------------------------------------

    quiz_attempt_map = {
        quiz.pk: []
        for quiz in quizzes
    }

    if quiz_ids:

        attempts = QuizAttempt.objects.filter(
            student=student,
            quiz_id__in=quiz_ids,
            status=QuizAttempt.Status.SUBMITTED,
        ).only(
            "quiz_id",
            "quiz_content_version_snapshot",
            "maximum_marks",
            "score",
            "status",
            "attempt_number",
            "started_at",
            "submitted_at",
        ).order_by(
            "-submitted_at",
            "-pk",
        )

        current_quiz_versions = {
            quiz.pk: quiz.content_version
            for quiz in quizzes
        }

        for attempt in attempts:

            current_version = current_quiz_versions.get(
                attempt.quiz_id
            )

            if (
                attempt.quiz_content_version_snapshot
                != current_version
            ):
                continue

            quiz_attempt_map.setdefault(
                attempt.quiz_id,
                [],
            ).append(attempt)

    quiz_rows = []
    passed_quiz_ids = set()

    for quiz in quizzes:

        valid_attempts = quiz_attempt_map.get(
            quiz.pk,
            [],
        )

        passed_attempts = [
            attempt
            for attempt in valid_attempts
            if quiz_attempt_is_passed(attempt)
        ]

        is_completed = bool(passed_attempts)

        if is_completed:
            passed_quiz_ids.add(quiz.pk)

        latest_attempt = (
            valid_attempts[0]
            if valid_attempts
            else None
        )

        highest_attempt = (
            max(
                valid_attempts,
                key=calculate_quiz_attempt_percentage,
            )
            if valid_attempts
            else None
        )

        quiz_rows.append({
            "content": quiz,
            "quiz": quiz,
            "attempts": valid_attempts,
            "attempt_count": len(valid_attempts),
            "passed_attempt_count": len(passed_attempts),
            "latest_attempt": latest_attempt,
            "highest_attempt": highest_attempt,
            "latest_score": (
                calculate_quiz_attempt_percentage(latest_attempt)
                if latest_attempt
                else None
            ),
            "highest_score": (
                calculate_quiz_attempt_percentage(highest_attempt)
                if highest_attempt
                else None
            ),
            "is_completed": is_completed,
            "status": (
                "completed"
                if is_completed
                else (
                    "attempted"
                    if valid_attempts
                    else "not_attempted"
                )
            ),
        })

    # --------------------------------------------------------
    # FINAL CHAPTER TOTALS
    # --------------------------------------------------------

    required_total = (
        len(videos)
        + len(pdfs)
        + len(quizzes)
    )

    completed_total = (
        len(completed_video_ids)
        + len(completed_pdf_ids)
        + len(passed_quiz_ids)
    )

    summary = _build_progress_summary(
        completed_total,
        required_total,
    )

    return {
        "chapter": chapter,
        **summary,

        "video_count": len(videos),
        "completed_video_count": len(completed_video_ids),

        "pdf_count": len(pdfs),
        "completed_pdf_count": len(completed_pdf_ids),

        "quiz_count": len(quizzes),
        "completed_quiz_count": len(passed_quiz_ids),

        "videos": video_rows,
        "pdfs": pdf_rows,
        "quizzes": quiz_rows,

        "completed_video_ids": completed_video_ids,
        "completed_pdf_ids": completed_pdf_ids,
        "passed_quiz_ids": passed_quiz_ids,
    }


# ============================================================
# SUBJECT PROGRESS
# ============================================================

def get_subject_progress(student, batch, subject):
    """
    Aggregate chapter progress for one published subject.

    Every chapter must belong to the supplied batch and subject.
    Only published chapters are included.
    """

    chapters = list(
        CourseChapter.objects.filter(
            batch=batch,
            subject=subject,
            status=PUBLISHED_STATUS,
        ).order_by(
            "chapter_order",
            "pk",
        )
    )

    chapter_rows = []

    required_total = 0
    completed_total = 0

    for chapter in chapters:

        progress = get_chapter_progress(
            student,
            chapter,
        )

        chapter_rows.append({
            "chapter": chapter,
            "progress": progress,
            **progress,
        })

        required_total += progress["required_total"]
        completed_total += progress["completed_total"]

    summary = _build_progress_summary(
        completed_total,
        required_total,
    )

    return {
        "subject": subject,
        **summary,
        "chapter_count": len(chapters),
        "completed_chapter_count": sum(
            1
            for row in chapter_rows
            if row["progress"]["is_complete"]
        ),
        "chapter_rows": chapter_rows,
    }


# ============================================================
# BATCH PROGRESS
# ============================================================

def get_batch_progress(student, batch):
    """
    Aggregate subject progress for one batch.

    Only published subjects and their published chapters
    contribute to the batch.
    """

    subjects = list(
        Subject.objects.filter(
            batch=batch,
            subject_status=PUBLISHED_STATUS,
        ).order_by(
            "pk",
        )
    )

    subject_rows = []

    required_total = 0
    completed_total = 0

    for subject in subjects:

        progress = get_subject_progress(
            student,
            batch,
            subject,
        )

        subject_rows.append({
            "subject": subject,
            "progress": progress,
            **progress,
        })

        required_total += progress["required_total"]
        completed_total += progress["completed_total"]

    summary = _build_progress_summary(
        completed_total,
        required_total,
    )

    return {
        "batch": batch,
        **summary,
        "subject_count": len(subjects),
        "completed_subject_count": sum(
            1
            for row in subject_rows
            if row["progress"]["is_complete"]
        ),
        "subject_rows": subject_rows,
    }


# ============================================================
# STUDENT PURCHASE ACCESS
# ============================================================

def get_student_active_unblocked_purchases(student):
    """
    Return only active purchases that are not blocked
    for this student.

    A block applies to its batch only.
    """

    blocked_batch_ids = BatchStudentAccess.objects.filter(
        student=student,
        is_blocked=True,
    ).values_list(
        "batch_id",
        flat=True,
    )

    return (
        StudentBatchPurchase.objects.filter(
            student=student,
            status=StudentBatchPurchase.Status.ACTIVE,
        )
        .exclude(
            batch_id__in=blocked_batch_ids,
        )
        .select_related(
            "batch",
        )
        .order_by(
            "-purchased_at",
            "-pk",
        )
    )


# ============================================================
# DASHBOARD ACTIVITY - ALL PUBLISHED CONTENT
# ============================================================

def _get_published_batch_activity_counts(student, batch):
    """
    Return dashboard activity totals for ALL published content in a batch.

    This deliberately differs from chapter/course completion, which remains
    restricted to published required content.
    """
    published_chapter_filter = {
        "chapter__batch": batch,
        "chapter__status": PUBLISHED_STATUS,
        "chapter__subject__subject_status": PUBLISHED_STATUS,
    }

    videos = list(
        ChapterVideo.objects.filter(
            **published_chapter_filter,
            status=PUBLISHED_STATUS,
        ).only("pk", "content_version")
    )
    video_ids = [item.pk for item in videos]
    video_activity = {}

    if video_ids:
        for record in StudentVideoProgress.objects.filter(
            student=student,
            video_id__in=video_ids,
        ).only(
            "video_id", "content_version", "duration_seconds", "watched_intervals"
        ):
            video_activity[(record.video_id, record.content_version)] = record

    completed_video_count = sum(
        1
        for item in videos
        if calculate_video_progress(
            video_activity.get((item.pk, item.content_version))
        )["is_completed"]
    )

    pdfs = list(
        ChapterPDF.objects.filter(
            **published_chapter_filter,
            status=PUBLISHED_STATUS,
        ).only("pk", "content_version")
    )
    pdf_ids = [item.pk for item in pdfs]
    pdf_activity = {}

    if pdf_ids:
        for record in StudentPDFProgress.objects.filter(
            student=student,
            pdf_id__in=pdf_ids,
        ).only(
            "pdf_id",
            "content_version",
            "first_opened_at",
        ):
            pdf_activity[(record.pdf_id, record.content_version)] = record

    completed_pdf_count = sum(
        1
        for item in pdfs
        if calculate_pdf_progress(
            pdf_activity.get((item.pk, item.content_version))
        )["is_completed"]
    )

    quizzes = list(
        ChapterQuiz.objects.filter(
            **published_chapter_filter,
            status=PUBLISHED_STATUS,
        ).only("pk", "content_version")
    )
    quiz_ids = [item.pk for item in quizzes]
    current_quiz_versions = {
        item.pk: item.content_version for item in quizzes
    }
    attempted_quiz_ids = set()
    completed_quiz_ids = set()
    total_attempts = 0
    passed_attempts = 0
    failed_attempts = 0

    if quiz_ids:
        attempts = QuizAttempt.objects.filter(
            student=student,
            quiz_id__in=quiz_ids,
            status=QuizAttempt.Status.SUBMITTED,
        ).only(
            "quiz_id",
            "quiz_content_version_snapshot",
            "maximum_marks",
            "score",
            "status",
        )

        for attempt in attempts:
            if (
                attempt.quiz_content_version_snapshot
                != current_quiz_versions.get(attempt.quiz_id)
            ):
                continue

            attempted_quiz_ids.add(attempt.quiz_id)
            total_attempts += 1

            if quiz_attempt_is_passed(attempt):
                completed_quiz_ids.add(attempt.quiz_id)
                passed_attempts += 1
            else:
                failed_attempts += 1

    return {
        "video_count": len(videos),
        "completed_video_count": completed_video_count,
        "pdf_count": len(pdfs),
        "completed_pdf_count": completed_pdf_count,
        "quiz_count": len(quizzes),
        "attempted_quiz_count": len(attempted_quiz_ids),
        "completed_quiz_count": len(completed_quiz_ids),
        "quiz_attempt_count": total_attempts,
        "passed_quiz_attempt_count": passed_attempts,
        "failed_quiz_attempt_count": failed_attempts,
    }


def _get_published_subject_activity_counts(student, batch, subject):
    """
    Return activity totals for ALL published content in one subject
    (required + optional), plus the student's completed activity.

    Only content in published chapters of this published subject is counted.
    """
    published_filter = {
        "chapter__batch": batch,
        "chapter__subject": subject,
        "chapter__status": PUBLISHED_STATUS,
        "chapter__subject__subject_status": PUBLISHED_STATUS,
    }

    videos = list(
        ChapterVideo.objects.filter(
            **published_filter,
            status=PUBLISHED_STATUS,
        ).only("pk", "content_version")
    )
    video_ids = [item.pk for item in videos]
    video_activity = {}

    if video_ids:
        for record in StudentVideoProgress.objects.filter(
            student=student,
            video_id__in=video_ids,
        ).only(
            "video_id",
            "content_version",
            "duration_seconds",
            "watched_intervals",
        ):
            video_activity[(record.video_id, record.content_version)] = record

    completed_video_count = sum(
        1
        for item in videos
        if calculate_video_progress(
            video_activity.get((item.pk, item.content_version))
        )["is_completed"]
    )

    pdfs = list(
        ChapterPDF.objects.filter(
            **published_filter,
            status=PUBLISHED_STATUS,
        ).only("pk", "content_version")
    )
    pdf_ids = [item.pk for item in pdfs]
    pdf_activity = {}

    if pdf_ids:
        for record in StudentPDFProgress.objects.filter(
            student=student,
            pdf_id__in=pdf_ids,
        ).only(
            "pdf_id",
            "content_version",
            "total_pages",
            "viewed_pages",
            "first_opened_at",
        ):
            pdf_activity[(record.pdf_id, record.content_version)] = record

    completed_pdf_count = sum(
        1
        for item in pdfs
        if calculate_pdf_progress(
            pdf_activity.get((item.pk, item.content_version))
        )["is_completed"]
    )

    quizzes = list(
        ChapterQuiz.objects.filter(
            **published_filter,
            status=PUBLISHED_STATUS,
        ).only("pk", "content_version")
    )
    quiz_ids = [item.pk for item in quizzes]
    current_quiz_versions = {
        item.pk: item.content_version for item in quizzes
    }
    attempted_quiz_ids = set()
    completed_quiz_ids = set()
    total_attempts = 0
    passed_attempts = 0
    failed_attempts = 0

    if quiz_ids:
        attempts = QuizAttempt.objects.filter(
            student=student,
            quiz_id__in=quiz_ids,
            status=QuizAttempt.Status.SUBMITTED,
        ).only(
            "quiz_id",
            "quiz_content_version_snapshot",
            "maximum_marks",
            "score",
            "status",
        )

        for attempt in attempts:
            if (
                attempt.quiz_content_version_snapshot
                != current_quiz_versions.get(attempt.quiz_id)
            ):
                continue

            attempted_quiz_ids.add(attempt.quiz_id)
            total_attempts += 1

            if quiz_attempt_is_passed(attempt):
                completed_quiz_ids.add(attempt.quiz_id)
                passed_attempts += 1
            else:
                failed_attempts += 1

    return {
        "video_count": len(videos),
        "completed_video_count": completed_video_count,
        "pdf_count": len(pdfs),
        "completed_pdf_count": completed_pdf_count,
        "quiz_count": len(quizzes),
        "attempted_quiz_count": len(attempted_quiz_ids),
        "completed_quiz_count": len(completed_quiz_ids),
        "quiz_attempt_count": total_attempts,
        "passed_quiz_attempt_count": passed_attempts,
        "failed_quiz_attempt_count": failed_attempts,
    }


# ============================================================
# OVERALL STUDENT PROGRESS
# ============================================================

def get_student_overall_progress(student):
    """
    Aggregate progress across all active, unblocked purchased batches.

    The overall percentage is calculated from combined item counts.
    It is NOT the average of batch percentages.
    """

    purchases = list(
        get_student_active_unblocked_purchases(student)
    )

    batch_rows = []

    required_total = 0
    completed_total = 0

    total_videos = 0
    completed_videos = 0

    total_pdfs = 0
    completed_pdfs = 0

    total_quizzes = 0
    attempted_quizzes = 0
    completed_quizzes = 0

    total_quiz_attempts = 0
    passed_quiz_attempts = 0
    failed_quiz_attempts = 0

    for purchase in purchases:

        batch = purchase.batch

        progress = get_batch_progress(
            student,
            batch,
        )

        batch_rows.append({
            "purchase": purchase,
            "batch": batch,
            "progress": progress,
            **progress,
        })

        required_total += progress["required_total"]
        completed_total += progress["completed_total"]

        # Dashboard counts ALL published content, including optional items.
        activity = _get_published_batch_activity_counts(student, batch)

        total_videos += activity["video_count"]
        completed_videos += activity["completed_video_count"]

        total_pdfs += activity["pdf_count"]
        completed_pdfs += activity["completed_pdf_count"]

        total_quizzes += activity["quiz_count"]
        attempted_quizzes += activity["attempted_quiz_count"]
        completed_quizzes += activity["completed_quiz_count"]

        total_quiz_attempts += activity["quiz_attempt_count"]
        passed_quiz_attempts += activity["passed_quiz_attempt_count"]
        failed_quiz_attempts += activity["failed_quiz_attempt_count"]

    summary = _build_progress_summary(
        completed_total,
        required_total,
    )

    return {
        **summary,

        "batch_count": len(batch_rows),
        "batch_rows": batch_rows,
        "purchases": purchases,

        "video_count": total_videos,
        "completed_video_count": completed_videos,

        "pdf_count": total_pdfs,
        "completed_pdf_count": completed_pdfs,

        "quiz_count": total_quizzes,
        "attempted_quiz_count": attempted_quizzes,
        "completed_quiz_count": completed_quizzes,

        "quiz_attempt_count": total_quiz_attempts,
        "passed_quiz_attempt_count": passed_quiz_attempts,
        "failed_quiz_attempt_count": failed_quiz_attempts,
    }