"""NeoLearner Admin Analytics data service.

Replace admins/analytics_services.py with this file.
No model changes or migrations are required.
All figures are calculated from the current NeoLearner models.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from admins.models import Batch, Subject, Teacher, TeacherBatch, TeacherSubject
from courses.models import ChapterVideo, ChapterPDF, ChapterQuiz
from live_classes.models import LiveClass, LiveAttendance
from orders.models import Order, OrderItem, Payment, Refund, RefundItem, StudentBatchPurchase
from students.models import StudentProfile, StudentVideoProgress, StudentPDFProgress, QuizAttempt

User = get_user_model()
ZERO = Decimal("0.00")


def money(value):
    try:
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return ZERO


def pct(part, whole):
    return round((float(part) / float(whole)) * 100, 1) if whole else 0.0


def day_start(day):
    value = datetime.combine(day, time.min)
    return timezone.make_aware(value, timezone.get_current_timezone()) if timezone.is_aware(timezone.now()) else value


def parse_date(value, fallback):
    try:
        return date.fromisoformat(value) if value else fallback
    except (TypeError, ValueError):
        return fallback


def resolve_analytics_period(params):
    today = timezone.localdate()
    key = (params.get("range") or "30d").strip()
    if key == "today":
        start = end = today
    elif key == "7d":
        start, end = today - timedelta(days=6), today
    elif key == "month":
        start, end = today.replace(day=1), today
    elif key == "3m":
        start, end = today - timedelta(days=89), today
    elif key == "year":
        start, end = today.replace(month=1, day=1), today
    elif key == "custom":
        start = parse_date(params.get("start"), today - timedelta(days=29))
        end = parse_date(params.get("end"), today)
        if start > end:
            start, end = end, start
        end = min(end, today)
        start = min(start, end)
    else:
        key = "30d"
        start, end = today - timedelta(days=29), today
    return {
        "range_key": key, "start_date": start, "end_date": end,
        "start_dt": day_start(start), "end_dt": day_start(end + timedelta(days=1)),
    }


def daily_rows(start, end, mapping):
    # Cap daily points at 366 for chart performance; preserve the full period in totals.
    first = max(start, end - timedelta(days=365))
    rows, cursor = [], first
    while cursor <= end:
        rows.append({"date": cursor.isoformat(), "label": cursor.strftime("%d %b"), "value": mapping.get(cursor, 0)})
        cursor += timedelta(days=1)
    return rows


def student_accounts():
    return User.objects.filter(is_staff=False, is_superuser=False, teacher_profile__isnull=True)


def scoped_payment_totals(payment_qs, selected_batch):
    total, by_day = ZERO, defaultdict(lambda: ZERO)
    payments = payment_qs.select_related("order").prefetch_related("order__items")
    for payment in payments:
        amount = money(payment.amount)
        if selected_batch:
            items = list(payment.order.items.all())
            all_items = sum((money(item.final_price) for item in items), ZERO)
            selected_items = sum((money(item.final_price) for item in items if item.batch_id == selected_batch.pk), ZERO)
            if all_items <= ZERO or selected_items <= ZERO:
                continue
            amount = money(amount * selected_items / all_items)
        total += amount
        if payment.captured_at:
            stamp = timezone.localtime(payment.captured_at) if timezone.is_aware(payment.captured_at) else payment.captured_at
            by_day[stamp.date()] += amount
    return money(total), by_day


def scoped_refund_totals(refund_qs, selected_batch):
    total, by_day = ZERO, defaultdict(lambda: ZERO)
    if selected_batch:
        rows = RefundItem.objects.filter(refund__in=refund_qs, order_item__batch=selected_batch).select_related("refund")
        for row in rows:
            amount = money(row.refund_amount)
            total += amount
            stamp = row.refund.processed_at
            if stamp:
                stamp = timezone.localtime(stamp) if timezone.is_aware(stamp) else stamp
                by_day[stamp.date()] += amount
    else:
        for refund in refund_qs:
            amount = money(refund.refunded_amount)
            total += amount
            stamp = refund.processed_at
            if stamp:
                stamp = timezone.localtime(stamp) if timezone.is_aware(stamp) else stamp
                by_day[stamp.date()] += amount
    return money(total), by_day


def learning_metrics(batch_qs, enrolled_ids):
    videos = ChapterVideo.objects.filter(chapter__batch__in=batch_qs, status="published", is_required=True)
    pdfs = ChapterPDF.objects.filter(chapter__batch__in=batch_qs, status="published", is_required=True)
    quizzes = ChapterQuiz.objects.filter(chapter__batch__in=batch_qs, status="published", is_required=True)
    student_count = len(enrolled_ids)
    video_total, pdf_total, quiz_total = videos.count(), pdfs.count(), quizzes.count()
    video_done = StudentVideoProgress.objects.filter(student_id__in=enrolled_ids, video__in=videos, status=StudentVideoProgress.Status.COMPLETED).values("student_id", "video_id").distinct().count()
    pdf_done = StudentPDFProgress.objects.filter(student_id__in=enrolled_ids, pdf__in=pdfs, progress_percentage__gte=80).values("student_id", "pdf_id").distinct().count()
    quiz_done = QuizAttempt.objects.filter(student_id__in=enrolled_ids, quiz__in=quizzes, status__in=[QuizAttempt.Status.SUBMITTED, QuizAttempt.Status.TIMED_OUT]).values("student_id", "quiz_id").distinct().count()
    vd, pd, qd = video_total * student_count, pdf_total * student_count, quiz_total * student_count
    return {
        "video_total": video_total, "video_completed": video_done, "video_completion_rate": pct(video_done, vd),
        "pdf_total": pdf_total, "pdf_completed": pdf_done, "pdf_completion_rate": pct(pdf_done, pd),
        "quiz_total": quiz_total, "quiz_attempted": quiz_done, "quiz_participation_rate": pct(quiz_done, qd),
        "learning_student_count": student_count,
    }


def batch_snapshot(batch, today):
    status = batch.batch_status
    if status != "published":
        lifecycle = status
    elif batch.publish_datetime and batch.publish_datetime.date() > today:
        lifecycle = "upcoming"
    elif batch.course_end_date and batch.course_end_date < today:
        lifecycle = "completed"
    else:
        lifecycle = "ongoing"
    return lifecycle


def build_admin_analytics_data(params):
    period = resolve_analytics_period(params)
    selected_batch = Batch.objects.filter(pk=params.get("batch")) .first() if str(params.get("batch") or "").isdigit() else None
    batches = Batch.objects.order_by("batch_name")
    scoped_batches = batches.filter(pk=selected_batch.pk) if selected_batch else batches
    batch_ids = list(scoped_batches.values_list("pk", flat=True))
    today = timezone.localdate()
    mode = params.get("view", "overall")
    if mode not in {"overall", "batch", "compare"}:
        mode = "overall"

    # Platform registered-student count deliberately remains platform-wide, even in a batch report.
    users = student_accounts()
    total_students = users.count()
    active_students = users.filter(is_active=True).count()
    purchases = StudentBatchPurchase.objects.filter(batch_id__in=batch_ids)
    enrolled_ids = set(purchases.values_list("student_id", flat=True).distinct())
    active_enrolled_ids = set(purchases.filter(status=StudentBatchPurchase.Status.ACTIVE).values_list("student_id", flat=True).distinct())

    registration_qs = StudentProfile.objects.filter(joined_at__gte=period["start_dt"], joined_at__lt=period["end_dt"], user__in=users)
    registration_by_day = defaultdict(int)
    if selected_batch:
        registration_qs = registration_qs.filter(user_id__in=enrolled_ids)
    registrations_period = registration_qs.count()
    for row in registration_qs.annotate(day=TruncDate("joined_at")).values("day").annotate(total=Count("id")).order_by("day"):
        if row["day"]:
            registration_by_day[row["day"]] = row["total"]

    if selected_batch:
        teacher_links = TeacherBatch.objects.filter(batch=selected_batch)
        total_teachers = teacher_links.values("teacher_id").distinct().count()
        active_teachers = teacher_links.filter(is_active=True, teacher__is_blocked=False).values("teacher_id").distinct().count()
        active_assignments = teacher_links.filter(is_active=True).count()
    else:
        total_teachers = Teacher.objects.count()
        active_teachers = Teacher.objects.filter(is_blocked=False).count()
        active_assignments = TeacherBatch.objects.filter(is_active=True).count()

    total_batches = scoped_batches.count()
    batch_status_counts = {key: scoped_batches.filter(batch_status=key).count() for key in ("draft", "published", "archived")}
    lifecycle_counts = {key: 0 for key in ("upcoming", "ongoing", "completed")}
    for batch in scoped_batches.only("pk", "batch_status", "publish_datetime", "course_end_date"):
        state = batch_snapshot(batch, today)
        if state in lifecycle_counts:
            lifecycle_counts[state] += 1

    subjects = Subject.objects.filter(batch_id__in=batch_ids)
    total_subjects = subjects.count()
    published_subjects = subjects.filter(subject_status="published").count()

    orders = Order.objects.filter(created_at__gte=period["start_dt"], created_at__lt=period["end_dt"], items__batch_id__in=batch_ids).distinct()
    payment_qs = Payment.objects.filter(created_at__gte=period["start_dt"], created_at__lt=period["end_dt"], order__items__batch_id__in=batch_ids).select_related("order").distinct()
    captured_qs = payment_qs.filter(status=Payment.Status.CAPTURED, order__status__in=[Order.Status.PAID, Order.Status.PARTIALLY_REFUNDED, Order.Status.REFUNDED])
    revenue_total, revenue_by_day = scoped_payment_totals(captured_qs, selected_batch)
    payment_status_counts = {key: payment_qs.filter(status=key).count() for key, _label in Payment.Status.choices}
    successful_payments = payment_qs.filter(status=Payment.Status.CAPTURED).count()

    refunds = Refund.objects.filter(status=Refund.Status.COMPLETED, processed_at__gte=period["start_dt"], processed_at__lt=period["end_dt"], order__items__batch_id__in=batch_ids).distinct()
    refund_total, refund_by_day = scoped_refund_totals(refunds, selected_batch)
    net_revenue = money(revenue_total - refund_total)

    period_purchases = StudentBatchPurchase.objects.filter(purchased_at__gte=period["start_dt"], purchased_at__lt=period["end_dt"], batch_id__in=batch_ids)
    enrollment_count = period_purchases.count()
    unique_enrolled_period = period_purchases.values("student_id").distinct().count()
    enrollment_by_day = defaultdict(int)
    for row in period_purchases.annotate(day=TruncDate("purchased_at")).values("day").annotate(total=Count("id")):
        if row["day"]:
            enrollment_by_day[row["day"]] = row["total"]

    learning = learning_metrics(scoped_batches, enrolled_ids)
    live_classes = LiveClass.objects.filter(batch_id__in=batch_ids, start_at__gte=period["start_dt"], start_at__lt=period["end_dt"])
    live_total = live_classes.count()
    live_completed = live_classes.filter(status="completed").count()
    live_cancelled = live_classes.filter(status="cancelled").count()
    live_no_show = live_classes.filter(status="no_show").count()
    live_scheduled = live_classes.filter(status="confirmed").count()
    attendance_total = LiveAttendance.objects.filter(live_class__in=live_classes, attended=True).count()
    unique_attendees = LiveAttendance.objects.filter(live_class__in=live_classes, attended=True).values("student_id").distinct().count()

    top_batches = list(period_purchases.values("batch_id", "batch__batch_name", "batch__batch_status").annotate(enrollments=Count("id"), students=Count("student_id", distinct=True)).order_by("-enrollments", "batch__batch_name")[:10])
    recent_orders = list(orders.select_related("user").prefetch_related("items").order_by("-created_at")[:10])
    recent_refunds = list(refunds.select_related("student", "order").order_by("-processed_at")[:10])

    # Comparison view: up to 5 explicitly selected batches; if none supplied, use top 5 by enrolment.
    compare_ids = [int(v) for v in params.getlist("compare_batch") if str(v).isdigit()][:5] if hasattr(params, "getlist") else []
    compare_qs = Batch.objects.filter(pk__in=compare_ids) if compare_ids else Batch.objects.filter(pk__in=[r["batch_id"] for r in top_batches[:5]])
    comparison_rows = []
    for batch in compare_qs.order_by("batch_name"):
        batch_purchases = period_purchases.filter(batch=batch)
        batch_payment_qs = captured_qs.filter(order__items__batch=batch).distinct()
        batch_revenue, _ = scoped_payment_totals(batch_payment_qs, batch)
        batch_refund_qs = refunds.filter(order__items__batch=batch).distinct()
        batch_refunds, _ = scoped_refund_totals(batch_refund_qs, batch)
        comparison_rows.append({"batch": batch, "students": batch_purchases.values("student_id").distinct().count(), "enrollments": batch_purchases.count(), "revenue": batch_revenue, "refunds": batch_refunds, "net_revenue": money(batch_revenue-batch_refunds)})

    range_options = [
        ("today", "Today"), ("7d", "Last 7 Days"), ("30d", "Last 30 Days"),
        ("month", "This Month"), ("3m", "Last 3 Months"), ("year", "This Year"),
    ]
    lifecycle_rows = [
        ("Upcoming", lifecycle_counts["upcoming"], "#f4bd4f"),
        ("Ongoing", lifecycle_counts["ongoing"], "#19dca0"),
        ("Completed", lifecycle_counts["completed"], "#ad91ff"),
    ]
    live_rows = [
        ("Total sessions", live_total, "#39c9ee"),
        ("Completed", live_completed, "#19dca0"),
        ("Scheduled", live_scheduled, "#f4bd4f"),
        ("Cancelled", live_cancelled, "#f58ba5"),
        ("No-show", live_no_show, "#fb9b55"),
    ]

    return {
        **period, "range_options": range_options, "lifecycle_rows": lifecycle_rows,
        "live_rows": live_rows, "view_mode": mode, "batches": batches, "selected_batch": selected_batch,
        "batch_id": str(selected_batch.pk) if selected_batch else "",
        "total_students": total_students, "active_students": active_students,
        "students_with_purchases": len(enrolled_ids), "students_without_purchases": max(0, total_students-len(enrolled_ids)),
        "enrolled_students": len(enrolled_ids), "active_enrolled_students": len(active_enrolled_ids),
        "registrations_period": registrations_period,
        "total_teachers": total_teachers, "active_teachers": active_teachers, "active_assignments": active_assignments,
        "total_batches": total_batches, "published_batches": batch_status_counts["published"], "batch_status_counts": batch_status_counts,
        "lifecycle_counts": lifecycle_counts, "total_subjects": total_subjects, "published_subjects": published_subjects,
        "order_count": orders.count(), "successful_payments": successful_payments, "payment_status_counts": payment_status_counts,
        "revenue_total": revenue_total, "refund_total": refund_total, "net_revenue": net_revenue,
        "enrollment_count": enrollment_count, "unique_enrolled_students_period": unique_enrolled_period,
        "learning": learning, "live_class_count": live_total, "completed_live_classes": live_completed,
        "scheduled_live_classes": live_scheduled, "cancelled_live_classes": live_cancelled,
        "no_show_live_classes": live_no_show, "attendance_count": attendance_total, "unique_attendees": unique_attendees,
        "top_batches": top_batches, "recent_orders": recent_orders, "recent_refunds": recent_refunds,
        "comparison_rows": comparison_rows,
        "revenue_chart": daily_rows(period["start_date"], period["end_date"], revenue_by_day),
        "refund_chart": daily_rows(period["start_date"], period["end_date"], refund_by_day),
        "registration_chart": daily_rows(period["start_date"], period["end_date"], registration_by_day),
        "enrollment_chart": daily_rows(period["start_date"], period["end_date"], enrollment_by_day),
    }