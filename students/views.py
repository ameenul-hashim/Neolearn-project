import re
import json
from decimal import Decimal
from admins.models import BatchStudentAccess
from PIL import Image, UnidentifiedImageError
from django.utils.dateparse import parse_date
from django.contrib.auth import (
    get_user_model,
    update_session_auth_hash,)
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import JsonResponse
from django.db.models import Q, Count, Prefetch
from django.utils import timezone
from django.db import transaction
from datetime import datetime, timedelta
from django.urls import reverse
from django.core.paginator import Paginator
from admins.models import FAQVideo
from admins.models import (
    Batch,
    Subject,
    Coupon,
)
from orders.models import (
    StudentBatchPurchase,
    Order,
    OrderCoupon,
    Refund,
)

from admins.models import (
    Batch,
    Subject,
    Teacher,
    TeacherBatch,
    TeacherSubject,
)

from orders.helpers import (
    get_refundable_order_items,
)
from admins.helpers import (
    normalize_coupon_code,
    calculate_student_cart_totals,
    calculate_general_cart_coupon,
    calculate_batch_coupon_for_cart,
    calculate_multi_checkout_coupon,
    get_available_student_coupons,
)
from .models import (
    StudentProfile,
    StudentWishlist,
    Cart,
    CartItem,
    CartCoupon,
    QuizAttempt,
    QuizAttemptAnswer,
    StudentVideoProgress,
    StudentPDFProgress,
)

from live_classes.models import LiveClass

from courses.models import (
    CourseChapter,
    ChapterVideo,
    ChapterPDF,
    ChapterQuiz,
    QuizQuestion,
    QuizOption,
)

import cloudinary.uploader

from .models import (
    StudentProfile,
    StudentWishlist,
    Cart,
    CartItem,
)

from .progress_services import (
    get_chapter_progress,
    get_subject_progress,
    get_batch_progress,
    get_student_overall_progress,
    calculate_quiz_attempt_percentage,
    quiz_attempt_is_passed,
    calculate_video_progress,
    calculate_pdf_progress,
    _get_published_batch_activity_counts,
    _get_published_subject_activity_counts,
)


# ============================================================
# STUDENT ACCESS HELPER
# ============================================================

def is_student_user(user):
    """
    Allow only normal student users inside the student area.

    Staff and superusers must use their respective areas.
    """
    return not user.is_staff and not user.is_superuser


# ============================================================
# PURCHASED LEARNING PROFILE COMPLETION GATE
# ============================================================

def _student_learning_profile_gate(request, *, json_response=False):
    """
    Protect purchased learning content until the student's first profile
    completion. Browsing and purchasing remain available.

    This gate is intentionally based on an ACTIVE purchase. A student with
    no active purchased batch is not forced to complete the profile.
    """
    if not is_student_user(request.user):
        return None

    has_active_purchase = StudentBatchPurchase.objects.filter(
        student=request.user,
        status=StudentBatchPurchase.Status.ACTIVE,
    ).exists()

    if not has_active_purchase:
        return None

    profile = StudentProfile.objects.filter(
        user=request.user,
    ).only("profile_completed").first()

    if profile and profile.profile_completed:
        return None

    profile_url = reverse("student_my_profile")
    message = (
        "Please complete your My Profile before accessing your purchased "
        "learning content."
    )

    if json_response:
        return JsonResponse(
            {
                "success": False,
                "profile_required": True,
                "redirect_url": profile_url,
                "message": message,
            },
            status=403,
        )

    messages.warning(request, message)
    return redirect(profile_url)



# ============================================================
# STUDENT DASHBOARD
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def dashboard_view(request):
    """Render one data-driven dashboard for new and enrolled students."""
    if not is_student_user(request.user):
        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )
        return redirect('signin')

    from live_classroom.models import ClassroomSession

    now = timezone.now()
    local_today = timezone.localdate()

    # This shared service is the source of truth for active, unblocked
    # purchases and the existing learning-progress calculations.
    overall = get_student_overall_progress(request.user)
    purchases = list(overall.get('purchases', []))
    batch_rows = overall.get('batch_rows', [])
    batch_ids = [purchase.batch_id for purchase in purchases]
    has_purchases = bool(purchases)

    # Select the most recently accessed batch as the primary Continue
    # Learning card. If the student has not started learning yet, fall back
    # to their most recently purchased active batch.
    recent_activity = []
    continue_batch = purchases[0].batch if purchases else None
    continue_url = ''

    if batch_ids:
        video_records = list(
            StudentVideoProgress.objects.filter(
                student=request.user,
                video__chapter__batch_id__in=batch_ids,
                video__status='published',
                video__chapter__status='published',
                video__chapter__subject__subject_status='published',
                last_watched_at__isnull=False,
            ).select_related(
                'video', 'video__chapter', 'video__chapter__subject',
                'video__chapter__batch',
            ).order_by('-last_watched_at', '-pk')[:8]
        )

        pdf_records = list(
            StudentPDFProgress.objects.filter(
                student=request.user,
                pdf__chapter__batch_id__in=batch_ids,
                pdf__status='published',
                pdf__chapter__status='published',
                pdf__chapter__subject__subject_status='published',
                last_opened_at__isnull=False,
            ).select_related(
                'pdf', 'pdf__chapter', 'pdf__chapter__subject',
                'pdf__chapter__batch',
            ).order_by('-last_opened_at', '-pk')[:8]
        )

        quiz_records = list(
            QuizAttempt.objects.filter(
                student=request.user,
                quiz__chapter__batch_id__in=batch_ids,
                quiz__status='published',
                quiz__chapter__status='published',
                quiz__chapter__subject__subject_status='published',
                submitted_at__isnull=False,
            ).select_related(
                'quiz', 'quiz__chapter', 'quiz__chapter__subject',
                'quiz__chapter__batch',
            ).order_by('-submitted_at', '-pk')[:8]
        )

        for record in video_records:
            if record.content_version != max(int(record.video.content_version or 1), 1):
                continue
            chapter = record.video.chapter
            recent_activity.append({
                'kind': 'Video',
                'title': record.video.video_name,
                'batch': chapter.batch,
                'subject': chapter.subject,
                'chapter': chapter,
                'occurred_at': record.last_watched_at,
                'status': record.get_status_display(),
            })

        for record in pdf_records:
            if record.content_version != max(int(record.pdf.content_version or 1), 1):
                continue
            chapter = record.pdf.chapter
            recent_activity.append({
                'kind': 'PDF',
                'title': record.pdf.pdf_name,
                'batch': chapter.batch,
                'subject': chapter.subject,
                'chapter': chapter,
                'occurred_at': record.last_opened_at,
                'status': record.get_status_display(),
            })

        for record in quiz_records:
            if record.quiz_content_version_snapshot != max(int(record.quiz.content_version or 1), 1):
                continue
            chapter = record.quiz.chapter
            recent_activity.append({
                'kind': 'Quiz',
                'title': record.quiz.quiz_name,
                'batch': chapter.batch,
                'subject': chapter.subject,
                'chapter': chapter,
                'occurred_at': record.submitted_at,
                'status': record.get_status_display(),
            })

        recent_activity.sort(
            key=lambda item: item['occurred_at'] or now,
            reverse=True,
        )
        recent_activity = recent_activity[:6]

        if recent_activity:
            continue_batch = recent_activity[0]['batch']
            last_chapter = recent_activity[0]['chapter']
            continue_url = reverse(
                'my_learning_chapter',
                kwargs={
                    'batch_id': continue_batch.pk,
                    'subject_id': last_chapter.subject_id,
                    'chapter_id': last_chapter.pk,
                },
            )

    # If no learning activity exists yet, start at the most recently
    # purchased batch's subject list.
    if continue_batch and not continue_url:
        continue_url = reverse(
            'my_learning_batch',
            kwargs={'batch_id': continue_batch.pk},
        )

    # Prepare all active purchased batches for the multi-batch section.
    progress_by_batch_id = {
        row['batch'].pk: row for row in batch_rows
    }
    dashboard_batches = []
    for purchase in purchases:
        row = progress_by_batch_id.get(purchase.batch_id, {})
        progress = row.get('progress', row)
        dashboard_batches.append({
            'purchase': purchase,
            'batch': purchase.batch,
            'progress': progress,
            'progress_percentage': progress.get('progress_percentage'),
            'has_required_content': progress.get('has_required_content', False),
            'completed_total': progress.get('completed_total', 0),
            'required_total': progress.get('required_total', 0),
            'url': reverse(
                'my_learning_batch',
                kwargs={'batch_id': purchase.batch_id},
            ),
            'is_continue_batch': bool(
                continue_batch and purchase.batch_id == continue_batch.pk
            ),
        })

    # Upcoming and currently-running scheduled classes belong only to the
    # student's active purchased batches. A class is LIVE only when its
    # classroom session has actually been activated by a host.
    live_classes = []
    if batch_ids:
        candidate_classes = list(
            LiveClass.objects.filter(
                batch_id__in=batch_ids,
                status='confirmed',
                end_at__gte=now,
            ).select_related(
                'batch', 'subject', 'chapter', 'teacher', 'teacher__user',
            ).order_by('start_at', 'pk')[:12]
        )
        session_by_live_class_id = {
            session.live_class_id: session
            for session in ClassroomSession.objects.filter(
                live_class_id__in=[item.pk for item in candidate_classes],
            )
        }
        for live_class in candidate_classes:
            session = session_by_live_class_id.get(live_class.pk)
            is_live = bool(
                session
                and session.status == ClassroomSession.Status.LIVE
                and session.activated_at
                and not session.ended_at
            )
            if live_class.actual_end_at:
                continue
            if live_class.start_at > now and live_class.start_at.date() > (now + timedelta(days=7)).date():
                continue
            live_class.dashboard_is_live = is_live
            live_class.dashboard_session = session
            live_class.dashboard_teacher_name = (
                getattr(live_class.teacher, 'full_name', '')
                or live_class.teacher.user.get_full_name()
                or live_class.teacher.user.username
            )
            live_class.dashboard_start = timezone.localtime(live_class.start_at)
            live_class.dashboard_end = timezone.localtime(live_class.end_at)
            live_classes.append(live_class)

    # Profile completion is informational only here; existing purchase-time
    # profile gating remains enforced by My Learning views.
    profile = StudentProfile.objects.filter(user=request.user).first()
    display_name = (
        request.user.get_full_name().strip()
        or request.user.username
    )

    # Marketplace cards must be supplied by this view. The previous template
    # expected marketplace_batches/upcoming_batches, but the view omitted
    # them, which caused the empty-state message even when batches existed.
    visible_batches = list(
        Batch.objects.filter(
            marketplace_visible=True,
            batch_status__in=('published', 'archived'),
        )
        .exclude(pk__in=batch_ids)
        .order_by('-created_at', '-pk')[:24]
    )

    marketplace_batches = []
    upcoming_batches = []
    for batch in visible_batches:
        status = batch.marketplace_status
        if status == 'coming_soon':
            upcoming_batches.append(batch)
        else:
            marketplace_batches.append(batch)

    today_live_classes = [
        item for item in live_classes
        if timezone.localtime(item.start_at).date() == local_today
    ]
    future_live_classes = [
        item for item in live_classes
        if timezone.localtime(item.start_at).date() > local_today
    ]

    profile_required = bool(
        has_purchases
        and (profile is None or not profile.profile_completed)
    )

    context = {
        'display_name': display_name,
        'student_profile': profile,
        'profile_required': profile_required,
        'has_purchases': has_purchases,
        'greeting': (
            'Good morning' if timezone.localtime(now).hour < 12
            else 'Good afternoon' if timezone.localtime(now).hour < 17
            else 'Good evening'
        ),
        'today_date': timezone.localdate(),
        'marketplace_batches': marketplace_batches,
        'upcoming_batches': upcoming_batches,
        'today_live_classes': today_live_classes,
        'future_live_classes': future_live_classes,
        'today_live_class_count': len(today_live_classes),
        'active_batch_count': len(purchases),
        'overall_progress': overall,
        'dashboard_batches': dashboard_batches,
        'continue_batch': continue_batch,
        'continue_url': continue_url,
        'recent_activity': recent_activity,
        'upcoming_live_classes': live_classes,
        'completed_video_count': overall.get('completed_video_count', 0),
        'video_count': overall.get('video_count', 0),
        'completed_pdf_count': overall.get('completed_pdf_count', 0),
        'pdf_count': overall.get('pdf_count', 0),
        'attempted_quiz_count': overall.get('attempted_quiz_count', 0),
        'quiz_count': overall.get('quiz_count', 0),
        'completed_total': overall.get('completed_total', 0),
        'required_total': overall.get('required_total', 0),
        'overall_percentage': overall.get('progress_percentage'),
        'overall_has_required_content': overall.get('has_required_content', False),
    }

    return render(
        request,
        'students/dashboard/dashboard.html',
        context,
    )

    
# ============================================================
# STUDENT SETTINGS
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def student_settings_view(request):
    """
    Single student Settings page.

    Handles:
    - Full name
    - Primary phone number
    - Username
    - Email address
    - Password
    - Profile image

    Shared family phone numbers are allowed.
    """

    if not is_student_user(request.user):
        messages.error(
            request,
            "Student access required. Please use the student login area.",
        )
        return redirect("signin")

    User = get_user_model()

    profile, _ = StudentProfile.objects.get_or_create(
        user=request.user
    )

    def save_profile_image(image):
        """
        Validate and save a profile image to Cloudinary.
        Returns (success, message). The profile's existing image is kept
        unless the new image has been uploaded and saved successfully.
        """
        if not image:
            return False, "Please select a profile image."

        if image.size > 2 * 1024 * 1024:
            return False, "Image size must be 2 MB or smaller."

        extension = (
            "." + image.name.rsplit(".", 1)[-1].lower()
            if "." in image.name
            else ""
        )
        if extension not in {".jpg", ".jpeg", ".png"}:
            return False, "Choose a JPG or PNG image."

        try:
            image.seek(0)
            with Image.open(image) as opened_image:
                image_format = opened_image.format
                opened_image.verify()

            if image_format not in {"JPEG", "PNG"}:
                return False, "Choose a valid JPG or PNG image."

            image.seek(0)
        except (UnidentifiedImageError, OSError, ValueError):
            return False, (
                "The image could not be loaded. "
                "Please choose a valid JPG or PNG image."
            )

        old_public_id = profile.cloudinary_public_id

        try:
            uploaded_image = cloudinary.uploader.upload(
                image,
                folder="neolearn_profiles",
                resource_type="image",
                allowed_formats=["jpg", "jpeg", "png"],
            )

            profile.profile_image = uploaded_image["secure_url"]
            profile.cloudinary_public_id = uploaded_image["public_id"]
            profile.save(
                update_fields=["profile_image", "cloudinary_public_id"]
            )

            # Delete the previous Cloudinary image only after the new one
            # has successfully uploaded and the profile record has saved.
            if (
                old_public_id
                and old_public_id != profile.cloudinary_public_id
            ):
                try:
                    cloudinary.uploader.destroy(old_public_id)
                except Exception:
                    pass

            return True, "Profile image updated successfully."

        except Exception:
            return False, (
                "The profile image could not be uploaded. "
                "Please try again."
            )

    # ========================================================
    # SAVE SETTINGS
    # ========================================================

    if request.method == "POST":

        form_type = request.POST.get(
            "form_type",
            "",
        ).strip()

        # ====================================================
        # PERSONAL DETAILS
        # ====================================================

        if form_type == "personal":

            full_name = " ".join(
                request.POST.get("full_name", "").split()
            )

            phone = request.POST.get(
                "phone",
                "",
            ).strip()

            errors = []

            if not full_name:
                errors.append("Full name is required.")

            elif len(full_name) > 150:
                errors.append(
                    "Full name cannot exceed 150 characters."
                )

            # Phone number is optional.
            # Shared family numbers are intentionally allowed.
            if phone and not re.fullmatch(r"[6-9]\d{9}", phone):
                errors.append(
                    "Enter a valid 10-digit Indian mobile number "
                    "starting with 6, 7, 8, or 9."
                )

            # The updated profile form submits the photo and personal details
            # together using form_type="personal". Process the photo here too.
            image = request.FILES.get("profile_image")

            if errors:
                for error in errors:
                    messages.error(request, error)
                return redirect("student_settings")

            if image:
                image_saved, image_message = save_profile_image(image)
                if not image_saved:
                    messages.error(request, image_message)
                    return redirect("student_settings")

            name_parts = full_name.split(" ", 1)
            request.user.first_name = name_parts[0]
            request.user.last_name = (
                name_parts[1] if len(name_parts) > 1 else ""
            )
            request.user.save(update_fields=["first_name", "last_name"])

            # Shared family phone numbers are allowed; no uniqueness check.
            profile.phone = phone
            profile.save(update_fields=["phone"])

            if image:
                messages.success(
                    request,
                    "Profile photo and personal details updated successfully.",
                )
            else:
                messages.success(
                    request,
                    "Personal details updated successfully.",
                )

            return redirect("student_settings")

        # ====================================================
        # USERNAME AND EMAIL
        # ====================================================

        if form_type == "account":

            username = request.POST.get(
                "username",
                "",
            ).strip()

            email = request.POST.get(
                "email",
                "",
            ).strip()

            errors = []

            # -----------------------------
            # USERNAME VALIDATION
            # -----------------------------

            if not username:

                errors.append("Username is required.")

            elif len(username) > 150:

                errors.append(
                    "Username cannot exceed 150 characters."
                )

            else:

                try:
                    User._meta.get_field("username").clean(
                        username,
                        request.user,
                    )

                except ValidationError:

                    errors.append(
                        "Enter a valid username."
                    )

            # Check all user accounts, excluding the current account.
            if username and User.objects.filter(
                username__iexact=username
            ).exclude(
                pk=request.user.pk
            ).exists():

                errors.append(
                    "This username is already in use. "
                    "Choose another username."
                )

            # -----------------------------
            # EMAIL VALIDATION
            # -----------------------------

            if not email:

                errors.append(
                    "Email address is required."
                )

            elif len(email) > 254:

                errors.append(
                    "Email address cannot exceed 254 characters."
                )

            else:

                try:
                    validate_email(email)

                except ValidationError:

                    errors.append(
                        "Enter a valid email address."
                    )

            email_valid = (
                bool(email)
                and len(email) <= 254
                and not any(
                    error in errors
                    for error in [
                        "Enter a valid email address.",
                        "Email address is required.",
                        "Email address cannot exceed 254 characters.",
                    ]
                )
            )

            # Check the entire User table, including inactive accounts.
            if email_valid and User.objects.filter(
                email__iexact=email
            ).exclude(
                pk=request.user.pk
            ).exists():

                errors.append(
                    "This email address is already in use. "
                    "Use a different email address."
                )

            if errors:

                for error in errors:
                    messages.error(request, error)

            else:

                request.user.username = username
                request.user.email = email

                try:

                    request.user.save(
                        update_fields=[
                            "username",
                            "email",
                        ]
                    )

                    messages.success(
                        request,
                        "Username and email updated successfully.",
                    )

                except Exception:

                    messages.error(
                        request,
                        "Account details could not be saved. "
                        "Please check the username and try again.",
                    )

            return redirect("student_settings")

        # ====================================================
        # PASSWORD CHANGE
        # ====================================================

        if form_type == "password":

            current_password = request.POST.get(
                "current_password",
                "",
            )

            new_password = request.POST.get(
                "new_password",
                "",
            )

            confirm_password = request.POST.get(
                "confirm_password",
                "",
            )

            errors = []

            if not current_password:

                errors.append(
                    "Enter your current password."
                )

            elif not request.user.check_password(
                current_password
            ):

                errors.append(
                    "Your current password is incorrect."
                )

            if not new_password:

                errors.append(
                    "Enter a new password."
                )

            else:

                if len(new_password) < 8:
                    errors.append(
                        "Password must contain at least 8 characters."
                    )

                if not re.search(r"[A-Z]", new_password):
                    errors.append(
                        "Password must contain an uppercase letter."
                    )

                if not re.search(r"[a-z]", new_password):
                    errors.append(
                        "Password must contain a lowercase letter."
                    )

                if not re.search(r"\d", new_password):
                    errors.append(
                        "Password must contain a number."
                    )

                if not re.search(
                    r"[^A-Za-z0-9]",
                    new_password,
                ):
                    errors.append(
                        "Password must contain a special character."
                    )

                if request.user.check_password(new_password):
                    errors.append(
                        "Your new password must differ from "
                        "your current password."
                    )

            if new_password != confirm_password:

                errors.append(
                    "The new passwords do not match."
                )

            if errors:

                for error in errors:
                    messages.error(request, error)

            else:

                request.user.set_password(new_password)

                request.user.save(
                    update_fields=["password"]
                )

                # Keep the student logged in after changing password.
                update_session_auth_hash(
                    request,
                    request.user,
                )

                messages.success(
                    request,
                    "Password changed successfully.",
                )

            return redirect("student_settings")

        # ====================================================
        # PROFILE IMAGE
        # ====================================================

        if form_type == "image":
            image = request.FILES.get("profile_image")
            image_saved, image_message = save_profile_image(image)

            if image_saved:
                messages.success(request, image_message)
            else:
                messages.error(request, image_message)

            return redirect("student_settings")

        messages.error(
            request,
            "Invalid Settings form. Please try again.",
        )

        return redirect("student_settings")

    # ========================================================
    # DISPLAY SETTINGS PAGE
    # ========================================================

    full_name = " ".join(
        part
        for part in [
            request.user.first_name,
            request.user.last_name,
        ]
        if part
    ).strip()

    return render(
        request,
        "students/settings/settings.html",
        {
            "profile": profile,
            "full_name": full_name,
        },
    )

# ============================================================
# MARKETPLACE
# ============================================================

@login_required(login_url='signin')
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def marketplace_view(request):
    """Render all visible Marketplace batches with student-specific status and filters."""

    if not is_student_user(request.user):
        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )
        return redirect('signin')

    now = timezone.now()

    # All Batches is the default and includes every marketplace-visible
    # published or archived batch. Draft/hidden batches remain excluded.
    current_status = request.GET.get('status', 'all').strip().lower()
    search_query = request.GET.get('search', '').strip()
    subject_id = request.GET.get('subject', '').strip()
    batch_id = request.GET.get('batch_id', '').strip()
    teacher_id = request.GET.get('teacher', '').strip()
    sort_option = request.GET.get('sort', 'newest').strip().lower()
    discount_option = request.GET.get('discount', '').strip().lower()
    min_price = request.GET.get('min_price', '').strip()
    max_price = request.GET.get('max_price', '').strip()

    allowed_statuses = {
        'all', 'buy_now', 'coming_soon', 'admissions_closed', 'purchased'
    }
    if current_status not in allowed_statuses:
        current_status = 'all'

    allowed_discounts = {'', 'percentage', 'fixed', 'none'}
    if discount_option not in allowed_discounts:
        discount_option = ''

    # Keep the actual purchase timestamp for this student, not the batch's
    # creation/publish date. If multiple active records exist, use the latest.
    active_purchases = (
        StudentBatchPurchase.objects.filter(
            student=request.user,
            status=StudentBatchPurchase.Status.ACTIVE,
        )
        .order_by('purchased_at')
        .values_list('batch_id', 'purchased_at')
    )
    purchased_batch_dates = {
        batch_pk: purchased_at
        for batch_pk, purchased_at in active_purchases
    }
    purchased_batch_ids = set(purchased_batch_dates.keys())

    # Dynamic batch-name chips only use real visible Marketplace batches.
    marketplace_filter_batches = (
        Batch.objects.filter(
            marketplace_visible=True,
            batch_status__in=('published', 'archived'),
        )
        .order_by('batch_name')
    )

    batch_queryset = Batch.objects.filter(
        marketplace_visible=True,
        batch_status__in=('published', 'archived'),
    )

    if batch_id:
        try:
            batch_queryset = batch_queryset.filter(pk=int(batch_id))
        except (TypeError, ValueError):
            batch_id = ''

    if teacher_id:
        try:
            batch_queryset = batch_queryset.filter(assigned_teachers__pk=int(teacher_id))
        except (TypeError, ValueError):
            teacher_id = ''

    if subject_id:
        try:
            batch_queryset = batch_queryset.filter(subjects__pk=int(subject_id))
        except (TypeError, ValueError):
            subject_id = ''

    if search_query:
        batch_queryset = batch_queryset.filter(
            Q(batch_name__icontains=search_query)
            | Q(batch_description__icontains=search_query)
            | Q(subjects__subject_name__icontains=search_query)
        )

    # Convert to a list so the existing model status property and the exact
    # active offer price are evaluated consistently for each Marketplace card.
    batches = list(
        batch_queryset.distinct().prefetch_related('subjects', 'assigned_teachers')
    )

    for batch in batches:
        batch.marketplace_card_status = batch.marketplace_status
        batch.student_purchase_date = purchased_batch_dates.get(batch.pk)
        batch.current_selling_price = batch.get_current_price()
        original_price_value = float(batch.original_price or 0)
        current_price_value = float(batch.current_selling_price or 0)
        batch.has_current_discount = current_price_value < original_price_value
        batch.current_discount_amount = max(
            original_price_value - current_price_value, 0
        )

    # A student's purchase takes priority over the batch's current public status.
    if current_status == 'purchased':
        batches = [b for b in batches if b.pk in purchased_batch_ids]
    elif current_status == 'buy_now':
        batches = [
            b for b in batches
            if b.pk not in purchased_batch_ids and b.marketplace_card_status == 'buy_now'
        ]
    elif current_status == 'coming_soon':
        batches = [
            b for b in batches
            if b.pk not in purchased_batch_ids and b.marketplace_card_status == 'coming_soon'
        ]
    elif current_status == 'admissions_closed':
        batches = [
            b for b in batches
            if b.pk not in purchased_batch_ids and b.marketplace_card_status == 'admissions_closed'
        ]
    # current_status == 'all': deliberately do not remove any visible status.

    # Discount filter: blank means All Discounts (no discount filtering).
    if discount_option == 'percentage':
        batches = [
            b for b in batches
            if b.discount_type == 'percentage' and b.has_current_discount
        ]
    elif discount_option == 'fixed':
        batches = [
            b for b in batches
            if b.discount_type == 'fixed' and b.has_current_discount
        ]
    elif discount_option == 'none':
        batches = [b for b in batches if not b.has_current_discount]

    min_price_value = None
    max_price_value = None
    if min_price:
        try:
            min_price_value = float(min_price)
            if min_price_value < 0:
                min_price, min_price_value = '', None
        except (TypeError, ValueError):
            min_price, min_price_value = '', None
    if max_price:
        try:
            max_price_value = float(max_price)
            if max_price_value < 0:
                max_price, max_price_value = '', None
        except (TypeError, ValueError):
            max_price, max_price_value = '', None

    if min_price_value is not None:
        batches = [
            b for b in batches
            if float(b.current_selling_price or 0) >= min_price_value
        ]
    if max_price_value is not None:
        batches = [
            b for b in batches
            if float(b.current_selling_price or 0) <= max_price_value
        ]

    sort_choices = [
        ('newest', 'Newest'),
        ('oldest', 'Oldest'),
        ('a_z', 'A → Z'),
        ('z_a', 'Z → A'),
        ('price_low', 'Price: Low → High'),
        ('price_high', 'Price: High → Low'),
        ('discount', 'Highest Discount'),
    ]
    allowed_sorts = {value for value, _label in sort_choices}
    if sort_option not in allowed_sorts:
        sort_option = 'newest'

    if sort_option == 'oldest':
        batches.sort(key=lambda b: b.created_at)
    elif sort_option == 'a_z':
        batches.sort(key=lambda b: (b.batch_name or '').lower())
    elif sort_option == 'z_a':
        batches.sort(key=lambda b: (b.batch_name or '').lower(), reverse=True)
    elif sort_option == 'price_low':
        batches.sort(key=lambda b: float(b.current_selling_price or 0))
    elif sort_option == 'price_high':
        batches.sort(
            key=lambda b: float(b.current_selling_price or 0), reverse=True
        )
    elif sort_option == 'discount':
        batches.sort(
            key=lambda b: (b.current_discount_amount, b.created_at),
            reverse=True,
        )
    else:
        batches.sort(key=lambda b: b.created_at, reverse=True)

    # Keep the agreed 12 cards per page.
    paginator = Paginator(batches, 12)
    page_obj = paginator.get_page(request.GET.get('page'))
    batches = page_obj.object_list

    wishlisted_batch_ids = set(
        StudentWishlist.objects.filter(student=request.user)
        .values_list('batch_id', flat=True)
    )

    try:
        cart = Cart.objects.get(student=request.user)
        cart_batch_ids = set(cart.items.values_list('batch_id', flat=True))
    except Cart.DoesNotExist:
        cart_batch_ids = set()

    subjects = (
        Subject.objects.filter(
            batch__marketplace_visible=True,
            batch__batch_status__in=('published', 'archived'),
        )
        .order_by('subject_name')
        .distinct()
    )

    # Teacher filter data is retained for compatibility with existing views/templates.
    filter_batch_rows = list(
        marketplace_filter_batches.prefetch_related('assigned_teachers')
    )
    teacher_batch_counts = {}
    for filter_batch in filter_batch_rows:
        for assigned_teacher in filter_batch.assigned_teachers.all():
            teacher_batch_counts[assigned_teacher.pk] = (
                teacher_batch_counts.get(assigned_teacher.pk, 0) + 1
            )
    marketplace_filter_teachers = list(
        Teacher.objects.filter(pk__in=teacher_batch_counts.keys()).order_by('full_name')
    )
    for marketplace_teacher in marketplace_filter_teachers:
        marketplace_teacher.marketplace_batch_count = teacher_batch_counts.get(
            marketplace_teacher.pk, 0
        )

    return render(
        request,
        'students/marketplace/marketplace.html',
        {
            'batches': batches,
            'marketplace_filter_batches': marketplace_filter_batches,
            'subjects': subjects,
            'current_status': current_status,
            'search_query': search_query,
            'subject_id': subject_id,
            'batch_id': batch_id,
            'teacher_id': teacher_id,
            'marketplace_filter_teachers': marketplace_filter_teachers,
            'sort_option': sort_option,
            'sort_choices': sort_choices,
            'discount_option': discount_option,
            'min_price': min_price,
            'max_price': max_price,
            'wishlisted_batch_ids': wishlisted_batch_ids,
            'cart_batch_ids': cart_batch_ids,
            'purchased_batch_ids': purchased_batch_ids,
            'purchased_batch_dates': purchased_batch_dates,
            'page_obj': page_obj,
            'paginator': paginator,
        },
    )

# ============================================================
# MARKETPLACE DETAIL
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def marketplace_detail_view(request, batch_id):
    """Display the public details for a published Marketplace batch.

    This view deliberately reuses the existing Batch, Subject, Teacher,
    gallery, feature, demo, cart, wishlist and purchase records. It does not
    grant access to protected course chapters or lessons.
    """

    if not is_student_user(request.user):
        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )
        return redirect('signin')

    now = timezone.now()

    batch = get_object_or_404(
        Batch.objects.filter(
            batch_status__in=('published', 'archived'),
            marketplace_visible=True,
        ).prefetch_related(
            'gallery_images',
            'features',
        ),
        pk=batch_id,
    )

    # Only published subjects are displayed to Marketplace visitors.
    subjects = list(
        Subject.objects.filter(
            batch=batch,
            subject_status='published',
        ).annotate(
            published_chapter_count=Count(
                'course_chapters',
                filter=Q(course_chapters__status='published'),
                distinct=True,
            ),
        ).prefetch_related(
            Prefetch(
                'assigned_teachers',
                queryset=TeacherSubject.objects.filter(
                    batch=batch,
                    is_active=True,
                    teacher__is_blocked=False,
                ).select_related('teacher'),
                to_attr='active_teacher_assignments',
            ),
        ).order_by('created_at', 'pk')
    )

    # Add a convenient list of real assigned teacher profiles to each
    # subject. The related manager contains TeacherSubject assignments.
    for subject in subjects:
        subject.detail_teachers = [
            assignment.teacher
            for assignment in subject.active_teacher_assignments
        ]

    # Include teachers assigned either to the whole batch or to at least
    # one published subject in this batch. Never show blocked/inactive links.
    teachers = list(
        Teacher.objects.filter(
            is_blocked=False,
        ).filter(
            Q(
                assigned_batches__batch=batch,
                assigned_batches__is_active=True,
            )
            |
            Q(
                assigned_subjects__batch=batch,
                assigned_subjects__is_active=True,
                assigned_subjects__subject__subject_status='published',
            )
        ).distinct().order_by('full_name')
    )

    # Main thumbnail first, followed by the ordered additional gallery.
    gallery_images = []
    if batch.batch_thumbnail:
        gallery_images.append({
            'url': batch.batch_thumbnail.url,
            'alt': f'{batch.batch_name} main image',
            'is_main': True,
        })

    for gallery_image in batch.gallery_images.all():
        if gallery_image.image:
            gallery_images.append({
                'url': gallery_image.image.url,
                'alt': f'{batch.batch_name} gallery image',
                'is_main': False,
            })

    # Overall demo is optional. BatchDemo is a OneToOne relation.
    try:
        batch_demo = batch.demo
        if not (batch_demo.video_file or batch_demo.external_url):
            batch_demo = None
    except Batch.demo.RelatedObjectDoesNotExist:
        batch_demo = None

    # The supplied admins/models.py defines a batch-wide demo but does not
    # define a subject-demo model. Keep this empty until the actual subject
    # demo storage model is confirmed; do not fabricate demo URLs.
    subject_demos = []

    # Current student state: wishlist, cart and active purchase.
    is_wishlisted = StudentWishlist.objects.filter(
        student=request.user,
        batch=batch,
    ).exists()

    cart = Cart.objects.filter(student=request.user).first()
    is_in_cart = bool(
        cart and cart.items.filter(batch=batch).exists()
    )

    active_purchase = StudentBatchPurchase.objects.filter(
        student=request.user,
        batch=batch,
        status=StudentBatchPurchase.Status.ACTIVE,
    ).first()
    already_purchased = active_purchase is not None

    # Use the model's existing marketplace status and offer calculation.
    marketplace_status = batch.marketplace_status
    offer_is_active = batch.is_offer_active
    offer_end_timestamp = None
    if offer_is_active and batch.offer_end_date:
        offer_end_timestamp = int(batch.offer_end_date.timestamp())

    duration_parts = []
    if batch.course_duration_years:
        duration_parts.append(
            f"{batch.course_duration_years} "
            f"{'Year' if batch.course_duration_years == 1 else 'Years'}"
        )
    if batch.course_duration_months:
        duration_parts.append(
            f"{batch.course_duration_months} "
            f"{'Month' if batch.course_duration_months == 1 else 'Months'}"
        )
    course_duration_display = ' '.join(duration_parts) or 'Not specified'

    # Admission dates and course end date are existing Batch fields.
    admission_closing = batch.admission_close_datetime
    course_end_date = batch.course_end_date

    return render(
        request,
        'students/marketplace/marketplace-detail.html',
        {
            'batch': batch,
            'gallery_images': gallery_images,
            'subjects': subjects,
            'teachers': teachers,
            'batch_demo': batch_demo,
            'subject_demos': subject_demos,
            'is_wishlisted': is_wishlisted,
            'is_in_cart': is_in_cart,
            'already_purchased': already_purchased,
            'active_purchase': active_purchase,
            'marketplace_status': marketplace_status,
            'can_purchase': marketplace_status == 'buy_now' and not already_purchased,
            'offer_is_active': offer_is_active,
            'offer_end_timestamp': offer_end_timestamp,
            'course_duration_display': course_duration_display,
            'admission_closing': admission_closing,
            'course_end_date': course_end_date,
            'current_time': now,
        },
    )


# ============================================================
# WISHLIST PAGE
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def wishlist_view(request):
    """Show saved batches in every marketplace status for this student."""

    if not is_student_user(request.user):
        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )
        return redirect('signin')

    # A successfully purchased batch no longer needs to remain in Wishlist.
    # This deletes only StudentWishlist rows; cart records are never touched.
    active_purchased_ids = set(
        StudentBatchPurchase.objects.filter(
            student=request.user,
            status=StudentBatchPurchase.Status.ACTIVE,
        ).values_list('batch_id', flat=True)
    )
    if active_purchased_ids:
        StudentWishlist.objects.filter(
            student=request.user,
            batch_id__in=active_purchased_ids,
        ).delete()

    wishlist_items = list(
        StudentWishlist.objects.filter(student=request.user)
        .select_related('batch')
        .prefetch_related('batch__subjects', 'batch__assigned_teachers')
        .order_by('-created_at')
    )

    wishlist_batch_ids = [item.batch_id for item in wishlist_items]
    purchased_batch_ids = set(active_purchased_ids.intersection(wishlist_batch_ids))

    for item in wishlist_items:
        batch = item.batch
        batch.marketplace_card_status = batch.marketplace_status
        batch.is_already_purchased = batch.pk in purchased_batch_ids
        batch.current_selling_price = batch.get_current_price()
        batch.has_current_discount = (
            float(batch.current_selling_price or 0) < float(batch.original_price or 0)
        )

    cart_batch_ids = set(
        CartItem.objects.filter(
            cart__student=request.user,
            batch_id__in=wishlist_batch_ids,
        ).values_list('batch_id', flat=True)
    )

    wishlist_count = len(wishlist_items)
    cart_count = CartItem.objects.filter(cart__student=request.user).count()

    return render(
        request,
        'students/wishlist/wishlist.html',
        {
            'wishlist_items': wishlist_items,
            'wishlist_count': wishlist_count,
            'purchased_batch_ids': purchased_batch_ids,
            'cart_batch_ids': cart_batch_ids,
            'cart_count': cart_count,
        },
    )


# ============================================================
# TOGGLE WISHLIST
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def toggle_wishlist_view(request, batch_id):

    # ========================================================
    # STUDENT ACCESS
    # ========================================================

    if not is_student_user(request.user):

        if request.headers.get(
            'X-Requested-With'
        ) == 'XMLHttpRequest':

            return JsonResponse(
                {
                    'success': False,
                    'message': 'Student access required.',
                },
                status=403,
            )

        messages.error(
            request,
            'Student access required.'
        )

        return redirect('marketplace')

    # ========================================================
    # ONLY POST
    # ========================================================

    if request.method != 'POST':

        if request.headers.get(
            'X-Requested-With'
        ) == 'XMLHttpRequest':

            return JsonResponse(
                {
                    'success': False,
                    'message': 'Invalid wishlist request.',
                },
                status=400,
            )

        messages.error(
            request,
            'Invalid wishlist request.'
        )

        return redirect('marketplace')

    # ========================================================
    # EXPLICIT REMOVE (works for every saved batch status)
    # ========================================================

    if request.POST.get('wishlist_action') == 'remove' or request.POST.get('action') == 'remove':
        # Do not fetch/validate the Batch here. A saved wishlist row must be
        # removable even if its batch is Coming Soon, Admissions Closed,
        # archived, hidden from Marketplace, or otherwise unavailable.
        deleted_count, _ = StudentWishlist.objects.filter(
            student=request.user,
            batch_id=batch_id,
        ).delete()

        wishlist_count = StudentWishlist.objects.filter(
            student=request.user
        ).count()
        cart_count = CartItem.objects.filter(
            cart__student=request.user
        ).count()

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            if deleted_count:
                messages.info(request, 'Batch removed from your wishlist.')
            return JsonResponse({
                'success': True,
                'wishlisted': False,
                'removed': bool(deleted_count),
                'wishlist_count': wishlist_count,
                'cart_count': cart_count,
                'batch_id': batch_id,
            })

        if deleted_count:
            messages.info(request, 'Batch removed from your wishlist.')
        return redirect(request.META.get('HTTP_REFERER') or 'marketplace')

    # ========================================================
    # VALID MARKETPLACE BATCH
    # ========================================================

    batch = get_object_or_404(
        Batch,
        id=batch_id,
        batch_status__in=('published', 'archived'),
        marketplace_visible=True,
    )

    # ========================================================
    # CHECK EXISTING WISHLIST
    # ========================================================

    wishlist = StudentWishlist.objects.filter(
        student=request.user,
        batch=batch,
    ).first()

    # ========================================================
    # REMOVE
    # ========================================================

    if wishlist:

        wishlist.delete()

        wishlisted = False

    # ========================================================
    # ADD
    # ========================================================

    else:

        StudentWishlist.objects.create(
            student=request.user,
            batch=batch,
        )

        wishlisted = True

    # ========================================================
    # UPDATED COUNT
    # ========================================================

    wishlist_count = StudentWishlist.objects.filter(
        student=request.user
    ).count()

    # ========================================================
    # AJAX RESPONSE
    # ========================================================

    if request.headers.get(
        'X-Requested-With'
    ) == 'XMLHttpRequest':

        if wishlisted:
            messages.success(
                request,
                f'\"{batch.batch_name}\" has been added to your wishlist.'
            )
        else:
            messages.info(
                request,
                f'\"{batch.batch_name}\" has been removed from your wishlist.'
            )

        return JsonResponse(
            {
                'success': True,
                'wishlisted': wishlisted,
                'wishlist_count': wishlist_count,
                'cart_count': CartItem.objects.filter(cart__student=request.user).count(),
                'batch_id': batch.id,
                'message': (
                    f'\"{batch.batch_name}\" has been added to your wishlist.'
                    if wishlisted else
                    f'\"{batch.batch_name}\" has been removed from your wishlist.'
                ),
            }
        )

    # ========================================================
    # NORMAL POST FALLBACK
    # ========================================================

    if wishlisted:

        messages.success(
            request,
            f'"{batch.batch_name}" has been added to your wishlist.'
        )

    else:

        messages.info(
            request,
            f'"{batch.batch_name}" has been removed from your wishlist.'
        )

    return redirect('marketplace')


# ============================================================
# WISHLIST COUNT
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def wishlist_count_view(request):

    if not is_student_user(request.user):

        return JsonResponse(
            {
                'success': False,
                'count': 0,
                'message': 'Student access required.',
            },
            status=403,
        )

    count = StudentWishlist.objects.filter(
        student=request.user
    ).count()

    return JsonResponse(
        {
            'success': True,
            'count': count,
        }
    )


# ============================================================
# ADD TO CART
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def add_to_cart_view(request, batch_id):
    """Add a purchasable batch to the cart; supports AJAX and normal POST."""

    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    def cart_response(success, message, status=200, redirect_url=None):
        if is_ajax:
            # The Wishlist reloads after a successful AJAX action, so the
            # existing base_student message/toast UI can display this message.
            if success:
                messages.success(request, message)
            else:
                messages.error(request, message)

            cart_count = CartItem.objects.filter(cart__student=request.user).count()
            wishlist_count = StudentWishlist.objects.filter(student=request.user).count()
            return JsonResponse({
                'success': success,
                'message': message,
                'cart_count': cart_count,
                'wishlist_count': wishlist_count,
                'batch_id': batch_id,
                'redirect_url': reverse(redirect_url) if redirect_url else None,
            }, status=status)
        if success:
            messages.success(request, message)
        else:
            messages.info(request, message)
        return redirect(redirect_url or 'marketplace')

    if not is_student_user(request.user):
        if is_ajax:
            return JsonResponse({'success': False, 'message': 'Student access required.'}, status=403)
        messages.error(request, 'Admin login is not allowed here. Please use the admin login area.')
        return redirect('signin')

    if request.method != 'POST':
        return cart_response(False, 'Invalid cart request.', status=400)

    # Buy Now uses the same cart rules, then opens the cart immediately.
    buy_now = request.POST.get('buy_now') == '1'

    batch = get_object_or_404(
        Batch, id=batch_id, batch_status='published', marketplace_visible=True
    )

    if batch.marketplace_status != 'buy_now':
        return cart_response(False, 'This batch is not currently available for purchase.', status=400)

    if StudentBatchPurchase.objects.filter(
        student=request.user,
        batch=batch,
        status=StudentBatchPurchase.Status.ACTIVE,
    ).exists():
        return cart_response(
            True,
            f'"{batch.batch_name}" is already in your learning.',
            redirect_url='my_learning',
        )

    cart, _ = Cart.objects.get_or_create(student=request.user)
    _, item_created = CartItem.objects.get_or_create(cart=cart, batch=batch)

    if item_created:
        message = f'"{batch.batch_name}" has been added to your cart.'
    else:
        message = f'"{batch.batch_name}" is already in your cart.'

    return cart_response(
        True,
        message,
        redirect_url='cart' if buy_now else None,
    )


@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def cart_view(request):

    if not is_student_user(request.user):

        messages.error(
            request,
            "Student access required."
        )

        return redirect("signin")

    cart, created = Cart.objects.get_or_create(
        student=request.user
    )

    cart_items = list(
        cart.items
        .select_related("batch")
        .prefetch_related(
            "batch__subjects",
            "batch__assigned_teachers__teacher",
        )
    )

    # --------------------------------------------------------
    # CART-ONLY CURRENT BATCH PRICES
    # --------------------------------------------------------
    # The shared cart coupon helpers read batch.final_price.
    # That stored field can still contain an expired offer price.
    # Resolve the time-aware selling price for this Cart request and
    # override final_price only on these in-memory Batch instances.
    # Nothing is saved to the database, and no shared pricing logic
    # or Marketplace/Admin/Checkout code is changed.
    #
    # Active offer: get_current_price() returns the offer price.
    # Expired/no offer: get_current_price() returns original_price.
    # --------------------------------------------------------

    for cart_item in cart_items:
        batch = cart_item.batch
        batch.final_price = batch.get_current_price()

    # --------------------------------------------------------
    # CALCULATE CURRENT CART TOTALS
    # --------------------------------------------------------

    totals = calculate_student_cart_totals(
        cart,
        cart_items,
        request.user,
    )

    # --------------------------------------------------------
    # SHOW MESSAGES FOR INVALID COUPONS
    # --------------------------------------------------------

    for invalid in totals["invalid_coupons"]:

        messages.warning(
            request,
            (
                f"Coupon removed: "
                f"{invalid['reason']}"
            )
        )

    # --------------------------------------------------------
    # AVAILABLE COUPONS
    # --------------------------------------------------------

    coupon_catalog = get_available_student_coupons(
        cart_items,
        request.user,
        applied_entries=list(
            cart.cart_coupons
            .select_related("coupon", "batch")
        ),
    )

    cart_count = len(cart_items)

    return render(
        request,
        "students/cart/cart.html",
        {
            "cart": cart,
            "cart_items": cart_items,
            "cart_count": cart_count,

            "subtotal": totals["subtotal"],
            "discount_total": totals["discount_total"],
            "total": totals["total"],

            "applied_coupons": totals[
                "applied_coupons"
            ],

            # Full coupon catalog for the coupon panel.
            # Each card contains is_available/reason so the template can
            # keep relevant coupons visible while disabling incompatible ones.
            "coupon_catalog": coupon_catalog,

            # Backward-compatible key for any existing template code.
            "available_coupons": coupon_catalog,
        },
    )

# ============================================================
# REMOVE FROM CART
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def remove_from_cart_view(request, batch_id):

    if not is_student_user(request.user):

        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )

        return redirect('signin')

    if request.method != 'POST':

        messages.error(
            request,
            'Invalid cart request.'
        )

        return redirect('cart')

    try:

        cart = Cart.objects.get(
            student=request.user
        )

    except Cart.DoesNotExist:

        messages.info(
            request,
            'Your cart is already empty.'
        )

        return redirect('cart')

    cart_item = (
        CartItem.objects.filter(
            cart=cart,
            batch_id=batch_id,
        )
        .select_related(
            'batch'
        )
        .first()
    )

    if not cart_item:

        messages.warning(
            request,
            'This item is not in your cart.'
        )

        return redirect('cart')

    batch_name = cart_item.batch.batch_name

    cart_item.delete()

    messages.success(
        request,
        f'"{batch_name}" has been removed from your cart.'
    )

    return redirect('cart')


# ============================================================
# CLEAR CART
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def clear_cart_view(request):

    if not is_student_user(request.user):

        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )

        return redirect('signin')

    if request.method != 'POST':

        messages.error(
            request,
            'Invalid cart request.'
        )

        return redirect('cart')

    try:

        cart = Cart.objects.get(
            student=request.user
        )

    except Cart.DoesNotExist:

        messages.info(
            request,
            'Your cart is already empty.'
        )

        return redirect('cart')

    # --------------------------------------------------------
    # REMOVE TEMPORARY APPLIED COUPONS
    # --------------------------------------------------------

    cart.cart_coupons.all().delete()

    # --------------------------------------------------------
    # REMOVE CART ITEMS
    # --------------------------------------------------------

    deleted_count, _ = cart.items.all().delete()

    if deleted_count:

        messages.success(
            request,
            'Your cart has been cleared successfully.'
        )

    else:

        messages.info(
            request,
            'Your cart is already empty.'
        )

    return redirect('cart')

# ============================================================
# APPLY COUPON
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def apply_coupon_view(request):

    if not is_student_user(request.user):
        messages.error(request, "Student access required.")
        return redirect("signin")

    if request.method != "POST":
        messages.error(request, "Invalid coupon request.")
        return redirect("cart")

    cart, created = Cart.objects.get_or_create(
        student=request.user
    )

    code = normalize_coupon_code(
        request.POST.get("coupon_code")
    )

    if not code:
        messages.error(request, "Please enter a coupon code.")
        return redirect("cart")

    coupon = (
        Coupon.objects
        .filter(code__iexact=code)
        .prefetch_related("batch_rules__batch")
        .first()
    )

    if coupon is None:
        messages.error(request, "Invalid coupon code.")
        return redirect("cart")

    cart_items = list(
        cart.items
        .select_related("batch")
    )

    if not cart_items:
        messages.error(request, "Your cart is empty.")
        return redirect("cart")

    applied_entries = list(
        cart.cart_coupons
        .select_related("coupon", "batch")
    )

    # --------------------------------------------------------
    # Coupon already applied
    # --------------------------------------------------------
    if any(
        entry.coupon_id == coupon.pk
        for entry in applied_entries
    ):
        messages.info(
            request,
            "This coupon is already applied."
        )
        return redirect("cart")

    # --------------------------------------------------------
    # Cart batch information
    # --------------------------------------------------------
    cart_batch_ids = {
        item.batch_id
        for item in cart_items
    }

    multiple_batches = len(cart_batch_ids) > 1

    # --------------------------------------------------------
    # Already applied coupon modes
    # --------------------------------------------------------
    batch_entries = [
        entry
        for entry in applied_entries
        if entry.coupon.coupon_type == "batch_specific"
    ]

    multi_entries = [
        entry
        for entry in applied_entries
        if entry.coupon.coupon_type == "multi_checkout"
    ]

    general_entries = [
        entry
        for entry in applied_entries
        if entry.coupon.coupon_type == "general"
    ]

    # ========================================================
    # GENERAL COUPON
    # ========================================================
    if coupon.coupon_type == "general":

        if multiple_batches:
            messages.error(
                request,
                "General coupons are not available for multiple-batch checkout."
            )
            return redirect("cart")

        if general_entries:
            messages.error(
                request,
                "Only one general coupon can be applied."
            )
            return redirect("cart")

        if batch_entries or multi_entries:
            messages.error(
                request,
                "General coupons cannot be combined with another coupon mode."
            )
            return redirect("cart")

        result = calculate_general_cart_coupon(
            coupon,
            cart_items,
            student=request.user,
        )

        if not result["eligible"]:
            messages.error(
                request,
                result["reason"]
            )
            return redirect("cart")

        CartCoupon.objects.create(
            cart=cart,
            coupon=coupon,
            batch=None,
        )

    # ========================================================
    # MULTI CHECKOUT COUPON
    # ========================================================
    elif coupon.coupon_type == "multi_checkout":

        if not multiple_batches:
            messages.error(
                request,
                "Multi Checkout coupons require multiple batches in the cart."
            )
            return redirect("cart")

        if multi_entries:
            messages.error(
                request,
                "Only one Multi Checkout coupon can be applied."
            )
            return redirect("cart")

        if batch_entries:
            messages.error(
                request,
                "Multi Checkout cannot be combined with Batch Specific coupons."
            )
            return redirect("cart")

        if general_entries:
            messages.error(
                request,
                "Multi Checkout cannot be combined with General coupons."
            )
            return redirect("cart")

        result = calculate_multi_checkout_coupon(
            coupon,
            cart_items,
            student=request.user,
        )

        if not result["eligible"]:
            messages.error(
                request,
                result["reason"]
            )
            return redirect("cart")

        CartCoupon.objects.create(
            cart=cart,
            coupon=coupon,
            batch=None,
        )

    # ========================================================
    # BATCH SPECIFIC COUPON
    # ========================================================
    elif coupon.coupon_type == "batch_specific":

        if multi_entries:
            messages.error(
                request,
                "Batch Specific coupons cannot be combined with Multi Checkout."
            )
            return redirect("cart")

        if general_entries:
            messages.error(
                request,
                "Batch Specific coupons cannot be combined with General coupons."
            )
            return redirect("cart")

        # IMPORTANT:
        # marketplace_visible is NOT checked here.
        #
        # A Batch Specific coupon can be hidden from the
        # marketplace but still be applied manually using
        # its coupon code.
        #
        # The actual coupon eligibility is checked below.

        result = calculate_batch_coupon_for_cart(
            coupon,
            cart_items,
            student=request.user,
        )

        if not result["eligible"]:
            messages.error(
                request,
                result["reason"]
            )
            return redirect("cart")

        selected_batch = result.get("batch")

        if selected_batch is None:
            messages.error(
                request,
                "This coupon is not connected to a cart batch."
            )
            return redirect("cart")

        # ----------------------------------------------------
        # Exactly one Batch Specific coupon per batch
        # ----------------------------------------------------
        if any(
            entry.batch_id == selected_batch.pk
            for entry in batch_entries
        ):
            messages.error(
                request,
                f"Only one Batch Specific coupon can be applied to "
                f"{selected_batch.batch_name} at a time."
            )
            return redirect("cart")

        CartCoupon.objects.create(
            cart=cart,
            coupon=coupon,
            batch=selected_batch,
        )

    # ========================================================
    # INVALID COUPON TYPE
    # ========================================================
    else:
        messages.error(
            request,
            "Invalid coupon type."
        )
        return redirect("cart")

    # ========================================================
    # SUCCESS
    # ========================================================
    messages.success(
        request,
        f"Coupon {coupon.code} applied successfully."
    )

    return redirect("cart")

# ============================================================
# REMOVE COUPON
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def remove_coupon_view(request, coupon_id):

    if not is_student_user(request.user):

        messages.error(
            request,
            "Student access required."
        )

        return redirect("signin")

    if request.method != "POST":

        messages.error(
            request,
            "Invalid coupon request."
        )

        return redirect("cart")

    try:

        cart = Cart.objects.get(
            student=request.user
        )

    except Cart.DoesNotExist:

        messages.info(
            request,
            "Your cart is empty."
        )

        return redirect("cart")

    cart_coupon = (
        CartCoupon.objects
        .filter(
            cart=cart,
            coupon_id=coupon_id,
        )
        .select_related("coupon")
        .first()
    )

    if not cart_coupon:

        messages.warning(
            request,
            "This coupon is not applied."
        )

        return redirect("cart")

    code = cart_coupon.coupon.code

    cart_coupon.delete()

    messages.success(
        request,
        f"Coupon {code} removed successfully."
    )

    return redirect("cart")

# ============================================================
# MY LEARNING
# ============================================================


@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def my_learning_view(request):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )
    if profile_gate_response is not None:
        return profile_gate_response


    # ========================================================
    # STUDENT ACCESS VALIDATION
    # ========================================================

    if not is_student_user(request.user):
        messages.error(
            request,
            "Admin login is not allowed here. Please use the admin login area."
        )
        return redirect("signin")

    # ========================================================
    # FETCH ACTIVE PURCHASED BATCHES
    # ========================================================

    purchased_batches = list(
        StudentBatchPurchase.objects.filter(
            student=request.user,
            status=StudentBatchPurchase.Status.ACTIVE,
        )
        .select_related(
            "batch",
            "order",
            "order_item",
        )
        .order_by("-purchased_at")
    )

    # ========================================================
    # GET PURCHASED BATCH IDS
    # ========================================================

    batch_ids = {
        purchase.batch_id
        for purchase in purchased_batches
    }

    # ========================================================
    # ACTIVE TEACHER-BATCH ASSIGNMENTS
    # ========================================================

    active_batch_assignments = TeacherBatch.objects.filter(
        batch_id__in=batch_ids,
        is_active=True,
        teacher__is_blocked=False,
        teacher__user__is_active=True,
    ).values_list(
        "batch_id",
        "teacher_id",
    )

    valid_batch_teacher_pairs = set(
        active_batch_assignments
    )

    # ========================================================
    # ACTIVE TEACHER-SUBJECT ASSIGNMENTS
    # ========================================================

    subject_assignments = (
        TeacherSubject.objects.filter(
            batch_id__in=batch_ids,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        )
        .select_related("teacher")
        .order_by("teacher__full_name")
    )

    # ========================================================
    # GROUP UNIQUE TEACHERS BY BATCH
    # ========================================================

    teachers_by_batch = {}

    for assignment in subject_assignments:

        assignment_key = (
            assignment.batch_id,
            assignment.teacher_id,
        )

        # Teacher must also have an active batch assignment.
        if assignment_key not in valid_batch_teacher_pairs:
            continue

        batch_teachers = teachers_by_batch.setdefault(
            assignment.batch_id,
            {},
        )

        # Prevent duplicate teachers appearing in the same batch.
        batch_teachers[assignment.teacher_id] = (
            assignment.teacher
        )

    # ========================================================
    # ATTACH TEACHER DATA TO PURCHASED BATCHES
    # ========================================================

    for purchase in purchased_batches:

        assigned_teachers = teachers_by_batch.get(
            purchase.batch_id,
            {},
        )

        purchase.batch_teachers = list(
            assigned_teachers.values()
        )

        purchase.batch_teacher_count = len(
            purchase.batch_teachers
        )

    # ========================================================
    # RENDER MY LEARNING
    # ========================================================

    return render(
        request,
        "students/my_learning/my_learning.html",
        {
            "purchased_batches": purchased_batches,
        },
    )


# ============================================================
# MY LEARNING - BATCH SUBJECTS
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def my_learning_batch_view(request, batch_id):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )
    if profile_gate_response is not None:
        return profile_gate_response


    if not is_student_user(request.user):
        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )
        return redirect('signin')

    # A student can open this page only when the batch has an active purchase.
    purchase = get_object_or_404(
        StudentBatchPurchase.objects.select_related('batch'),
        student=request.user,
        batch_id=batch_id,
        status=StudentBatchPurchase.Status.ACTIVE,
    )

    batch = purchase.batch

    # Only published subjects belonging to this purchased batch.
    subjects = list(
        Subject.objects.filter(
            batch=batch,
            subject_status='published',
        ).order_by('subject_name')
    )

    subject_ids = [subject.pk for subject in subjects]

    # First collect teachers who still have an active assignment to this batch.
    active_batch_teacher_pairs = set(
        TeacherBatch.objects.filter(
            batch=batch,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        ).values_list(
            'batch_id',
            'teacher_id',
        )
    )

    # Then fetch active teacher-to-subject assignments for these subjects.
    subject_assignments = (
        TeacherSubject.objects.filter(
            batch=batch,
            subject_id__in=subject_ids,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        )
        .select_related('teacher', 'teacher__user', 'subject')
        .order_by('teacher__full_name', 'teacher_id')
    )

    # Group unique, valid teachers by subject.
    teachers_by_subject = {}

    for assignment in subject_assignments:

        # The teacher must also have an active TeacherBatch assignment
        # for this exact batch.
        if (
            assignment.batch_id,
            assignment.teacher_id,
        ) not in active_batch_teacher_pairs:
            continue

        subject_teachers = teachers_by_subject.setdefault(
            assignment.subject_id,
            {},
        )

        # A teacher assigned through multiple records must appear once.
        subject_teachers[assignment.teacher_id] = assignment.teacher

    # Attach display values to each subject for the template.
    for subject in subjects:

        assigned_teachers = teachers_by_subject.get(
            subject.pk,
            {},
        )

        subject.card_teachers = list(
            assigned_teachers.values()
        )

        subject.card_teacher_count = len(
            subject.card_teachers
        )

        # The card displays at most three overlapping avatars.
        subject.card_teacher_preview = subject.card_teachers[:3]

        # The +N avatar is shown only when there are more than three.
        subject.card_teacher_extra_count = max(
            subject.card_teacher_count - 3,
            0,
        )

    return render(
        request,
        'students/my_learning/batch_subjects.html',
        {
            'batch': batch,
            'subjects': subjects,
        },
    )

# ============================================================
# MY LEARNING - SUBJECT CHAPTERS
# ============================================================

@login_required(login_url='signin')
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True
)
def my_learning_subject_view(request, batch_id, subject_id):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )
    if profile_gate_response is not None:
        return profile_gate_response


    if not is_student_user(request.user):
        messages.error(
            request,
            'Admin login is not allowed here. Please use the admin login area.'
        )
        return redirect('signin')

    purchase = get_object_or_404(
        StudentBatchPurchase.objects.select_related(
            'batch'
        ),
        student=request.user,
        batch_id=batch_id,
        status=StudentBatchPurchase.Status.ACTIVE,
    )

    batch = purchase.batch

    subject = get_object_or_404(
        Subject,
        id=subject_id,
        batch=batch,
        subject_status='published',
    )

    chapters = (
        CourseChapter.objects
        .filter(
            batch=batch,
            subject=subject,
            status='published',
        )
        .order_by(
            'chapter_order',
            'pk',
        )
    )

    return render(
        request,
        'students/my_learning/subject_chapters.html',
        {
            'batch': batch,
            'subject': subject,
            'chapters': chapters,
        },
    )

# ============================================================
# MY LEARNING - CHAPTER CONTENT
# ============================================================


# ============================================================
# STUDENT LEARNING PROGRESS HELPERS
# ============================================================

QUIZ_PASS_PERCENTAGE = 60.0
VIDEO_COMPLETION_PERCENTAGE = 90.0


def _quiz_attempt_percentage(attempt):
    """Use the shared quiz score calculation."""
    return calculate_quiz_attempt_percentage(attempt)


def _quiz_attempt_is_passed(attempt):
    """Use the shared submitted-attempt and pass-threshold rule."""
    return quiz_attempt_is_passed(attempt)


def _build_chapter_learning_progress(student, chapter, videos, pdfs, quizzes):
    """
    Compatibility adapter for the existing My Learning chapter page.

    Completion itself is delegated to progress_services.py so My Learning
    and the Learning Progress screens use exactly the same rules.
    Published optional content remains available to the My Learning page,
    but it is not counted as required progress.
    """
    from .progress_services import get_chapter_progress

    progress = get_chapter_progress(student, chapter)

    published_total = len(videos) + len(pdfs) + len(quizzes)
    required_total = progress["required_total"]

    return {
        "published_total": published_total,
        "required_total": required_total,
        "optional_published_total": max(published_total - required_total, 0),
        "completed_total": progress["completed_total"],
        "remaining_required_total": progress["remaining_total"],
        "progress_percentage": progress["progress_percentage"],
        "completed_video_ids": progress["completed_video_ids"],
        "completed_pdf_ids": progress["completed_pdf_ids"],
        "passed_quiz_ids": progress["passed_quiz_ids"],
        "quiz_pass_percentage": QUIZ_PASS_PERCENTAGE,
    }


# ============================================================
# MY LEARNING - CHAPTER CONTENT
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def my_learning_chapter_view(request, batch_id, subject_id, chapter_id):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )
    if profile_gate_response is not None:
        return profile_gate_response

    if not is_student_user(request.user):
        messages.error(
            request,
            "Admin login is not allowed here. Please use the admin login area.",
        )
        return redirect("signin")

    # VERIFY ACTIVE PURCHASE
    purchase = get_object_or_404(
        StudentBatchPurchase.objects.select_related("batch"),
        student=request.user,
        batch_id=batch_id,
        status=StudentBatchPurchase.Status.ACTIVE,
    )
    batch = purchase.batch

    # VERIFY SUBJECT AND CHAPTER ACCESS
    subject = get_object_or_404(
        Subject,
        pk=subject_id,
        batch=batch,
        subject_status="published",
    )
    chapter = get_object_or_404(
        CourseChapter,
        pk=chapter_id,
        batch=batch,
        subject=subject,
        status="published",
    )

    # LOAD PUBLISHED CHAPTER CONTENT
    # Materialize these querysets once so the exact same published items are
    # used for progress aggregation, restoration, and template rendering.
    videos = list(
        ChapterVideo.objects.filter(
            chapter=chapter,
            status="published",
        ).order_by("video_order", "pk")
    )

    pdfs = list(
        ChapterPDF.objects.filter(
            chapter=chapter,
            status="published",
        ).order_by("pdf_order", "pk")
    )

    # RESTORE SAVED PROGRESS FOR THE CURRENT CONTENT VERSION ONLY.
    # Older progress records remain historical and must not be displayed
    # as progress for a replacement video or PDF.
    video_progress_by_id = {}
    video_ids = [video.pk for video in videos]

    if video_ids:
        saved_video_progress = (
            StudentVideoProgress.objects.filter(
                student=request.user,
                video_id__in=video_ids,
            )
            .order_by("-last_watched_at", "-pk")
        )

        for progress in saved_video_progress:
            video = next(
                (item for item in videos if item.pk == progress.video_id),
                None,
            )
            if video is None:
                continue

            current_version = max(int(video.content_version or 1), 1)
            if progress.content_version != current_version:
                continue

            # Keep the newest matching record if legacy duplicate rows exist.
            if video.pk not in video_progress_by_id:
                video_progress_by_id[video.pk] = progress

    pdf_progress_by_id = {}
    pdf_ids = [pdf.pk for pdf in pdfs]

    if pdf_ids:
        saved_pdf_progress = (
            StudentPDFProgress.objects.filter(
                student=request.user,
                pdf_id__in=pdf_ids,
            )
            .order_by("-last_opened_at", "-pk")
        )

        for progress in saved_pdf_progress:
            pdf = next(
                (item for item in pdfs if item.pk == progress.pdf_id),
                None,
            )
            if pdf is None:
                continue

            current_version = max(int(pdf.content_version or 1), 1)
            if progress.content_version != current_version:
                continue

            # Keep the newest matching record if legacy duplicate rows exist.
            if pdf.pk not in pdf_progress_by_id:
                pdf_progress_by_id[pdf.pk] = progress

    # Attach the saved record to each content object for simple template use.
    for video in videos:
        video.student_progress = video_progress_by_id.get(video.pk)

    for pdf in pdfs:
        pdf.student_progress = pdf_progress_by_id.get(pdf.pk)

    quizzes = list(
        ChapterQuiz.objects.filter(
            chapter=chapter,
            status="published",
        ).order_by("quiz_order", "pk")
    )

    # Only published required items contribute to chapter progress.
    chapter_learning_progress = _build_chapter_learning_progress(
        request.user,
        chapter,
        videos,
        pdfs,
        quizzes,
    )

    # CLOSE EXPIRED ATTEMPTS. Timed-out attempts consume the limit.
    now = timezone.now()
    QuizAttempt.objects.filter(
        student=request.user,
        quiz__chapter=chapter,
        status=QuizAttempt.Status.IN_PROGRESS,
        expires_at__lte=now,
    ).update(
        status=QuizAttempt.Status.TIMED_OUT,
        submitted_at=now,
        score=0,
    )

    # FIND ACTIVE ATTEMPTS SO STUDENTS CAN RESUME THEIR TIMER
    active_quiz_attempts = {}
    active_attempts = (
        QuizAttempt.objects.filter(
            student=request.user,
            quiz__chapter=chapter,
            status=QuizAttempt.Status.IN_PROGRESS,
            expires_at__gt=now,
        )
        .select_related("quiz")
        .order_by("-started_at", "-pk")
    )

    for active_attempt in active_attempts:
        if active_attempt.quiz_id not in active_quiz_attempts:
            active_quiz_attempts[active_attempt.quiz_id] = active_attempt

    # SUBMITTED AND TIMED_OUT ATTEMPTS BOTH CONSUME AN ATTEMPT
    quiz_cards = []
    for quiz in quizzes:
        attempts_used = QuizAttempt.objects.filter(
            student=request.user,
            quiz=quiz,
            status__in=[
                QuizAttempt.Status.SUBMITTED,
                QuizAttempt.Status.TIMED_OUT,
            ],
        ).count()

        passed_attempts = QuizAttempt.objects.filter(
            student=request.user,
            quiz=quiz,
            quiz_content_version_snapshot=quiz.content_version,
            status=QuizAttempt.Status.SUBMITTED,
        ).only("maximum_marks", "score", "status")

        best_percentage = max(
            (
                _quiz_attempt_percentage(attempt)
                for attempt in passed_attempts
            ),
            default=0.0,
        )
        is_passed = quiz.pk in chapter_learning_progress["passed_quiz_ids"]

        quiz_cards.append(
            {
                "quiz": quiz,
                "active_attempt": active_quiz_attempts.get(quiz.pk),
                "attempts_used": attempts_used,
                "is_passed": is_passed,
                "best_percentage": best_percentage,
                "pass_percentage_required": QUIZ_PASS_PERCENTAGE,
            }
        )

    # DEFAULT QUIZ DISPLAY STATE
    quiz_attempt = None
    quiz_answers = []
    quiz_mode = "list"
    remaining_seconds = 0
    quiz_percentage = 0
    quiz_attempt_passed = False

    # OPEN A SPECIFIC ATTEMPT OR RESULT
    attempt_id = request.GET.get("attempt", "").strip()
    if attempt_id:
        quiz_attempt = get_object_or_404(
            QuizAttempt.objects.select_related("quiz", "quiz__chapter"),
            pk=attempt_id,
            student=request.user,
            quiz__chapter=chapter,
        )

        # CLOSE THIS ATTEMPT IF ITS TIMER HAS EXPIRED
        if (
            quiz_attempt.status == QuizAttempt.Status.IN_PROGRESS
            and timezone.now() >= quiz_attempt.expires_at
        ):
            now = timezone.now()
            quiz_attempt.status = QuizAttempt.Status.TIMED_OUT
            quiz_attempt.submitted_at = now
            quiz_attempt.score = 0
            quiz_attempt.save(
                update_fields=[
                    "status",
                    "submitted_at",
                    "score",
                    "updated_at",
                ]
            )

            # Keep the displayed attempt count consistent immediately.
            for card in quiz_cards:
                if card["quiz"].pk == quiz_attempt.quiz_id:
                    card["attempts_used"] += 1
                    break

        quiz_answers = list(quiz_attempt.answers.all().order_by("pk"))

        if quiz_attempt.status == QuizAttempt.Status.IN_PROGRESS:
            quiz_mode = "take"
            remaining_seconds = max(
                0,
                int(
                    (
                        quiz_attempt.expires_at - timezone.now()
                    ).total_seconds()
                ),
            )
        else:
            quiz_mode = "result"
            if quiz_attempt.maximum_marks:
                quiz_percentage = _quiz_attempt_percentage(quiz_attempt)

            quiz_attempt_passed = _quiz_attempt_is_passed(quiz_attempt)

    # --------------------------------------------------------
    # CHAPTER LIVE CLASSES
    # --------------------------------------------------------
    # The chapter view has already verified that this student owns an
    # ACTIVE purchase for this batch and that the subject/chapter belong
    # to that batch. Reuse that same verified scope for LiveClass records.
    chapter_live_classes = list(
        LiveClass.objects.filter(
            batch=batch,
            subject=subject,
            chapter=chapter,
        ).select_related(
            "batch",
            "subject",
            "chapter",
            "teacher",
        )
    )

    chapter_live_class_counts = {
        "total": len(chapter_live_classes),
        "upcoming": 0,
        "live": 0,
        "completed": 0,
        "cancelled": 0,
        "no_show": 0,
    }

    now = timezone.now()

    for live_class in chapter_live_classes:
        if live_class.status == "cancelled":
            display_status = "cancelled"
        elif live_class.status == "no_show":
            display_status = "no_show"
        elif live_class.status == "completed" or live_class.actual_end_at:
            display_status = "completed"
        elif (
            live_class.status == "confirmed"
            and live_class.actual_start_at
            and live_class.actual_start_at <= now
            and not live_class.actual_end_at
        ):
            display_status = "live"
        else:
            # A scheduled time passing does not start a class. Only the
            # Admin/Teacher start action sets actual_start_at.
            display_status = "upcoming"

        live_class.display_status = display_status
        live_class.local_start = timezone.localtime(live_class.start_at)
        live_class.local_end = timezone.localtime(live_class.end_at)
        live_class.duration_minutes = max(
            1,
            int((live_class.end_at - live_class.start_at).total_seconds() // 60),
        )
        if live_class.duration_minutes >= 60:
            hours, minutes = divmod(live_class.duration_minutes, 60)
            live_class.duration_display = (
                f"{hours} hr" if not minutes else f"{hours} hr {minutes} min"
            )
        else:
            live_class.duration_display = f"{live_class.duration_minutes} min"

        # The current ZIP contains provider identifiers but no student
        # meeting/join endpoint or provider URL builder. Do not fabricate
        # a meeting destination from provider_room_id.
        live_class.student_join_url = ""
        live_class.student_can_join = False

        chapter_live_class_counts[display_status] += 1

    # Live first, then nearest upcoming, then most recently completed,
    # followed by cancelled/no-show records. This keeps useful access at top.
    status_order = {
        "live": 0,
        "upcoming": 1,
        "completed": 2,
        "cancelled": 3,
        "no_show": 4,
    }

    chapter_live_classes.sort(
        key=lambda item: (
            status_order[item.display_status],
            item.start_at if item.display_status in {"live", "upcoming"}
            else -item.start_at.timestamp(),
            item.pk,
        )
    )

    return render(
        request,
        "students/my_learning/chapter_learning.html",
        {
            "batch": batch,
            "subject": subject,
            "chapter": chapter,
            "videos": videos,
            "pdfs": pdfs,
            "video_progress_by_id": video_progress_by_id,
            "pdf_progress_by_id": pdf_progress_by_id,
            "quizzes": quizzes,
            "quiz_cards": quiz_cards,
            "active_quiz_attempts": active_quiz_attempts,
            "quiz_attempt": quiz_attempt,
            "quiz_answers": quiz_answers,
            "quiz_mode": quiz_mode,
            "remaining_seconds": remaining_seconds,
            "quiz_percentage": quiz_percentage,
            "quiz_attempt_passed": quiz_attempt_passed,
            "quiz_pass_percentage": QUIZ_PASS_PERCENTAGE,
            "chapter_learning_progress": chapter_learning_progress,
            "chapter_live_classes": chapter_live_classes,
            "chapter_live_class_counts": chapter_live_class_counts,
        },
    )


# ============================================================
# STUDENT ORDER HISTORY
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def order_history_view(request):

    # ========================================================
    # STUDENT ACCESS
    # ========================================================

    if not is_student_user(request.user):

        messages.error(
            request,
            "Admin login is not allowed here. Please use the admin login area.",
        )

        return redirect("signin")

    # ========================================================
    # QUERY PARAMETERS
    # ========================================================

    search_query = request.GET.get(
        "search",
        "",
    ).strip()

    current_status = request.GET.get(
        "status",
        "all",
    ).strip().lower()

    date_range = request.GET.get(
        "date_range",
        "all",
    ).strip().lower()

    start_date_value = request.GET.get(
        "start_date",
        "",
    ).strip()

    end_date_value = request.GET.get(
        "end_date",
        "",
    ).strip()

    # ========================================================
    # VALID STATUS FILTERS
    # ========================================================

    allowed_statuses = {
    "all",
    "paid",
    "payment_failed",
    "cancelled",
    "partially_refunded",
    "refunded",
    }

    if current_status not in allowed_statuses:
        current_status = "all"

    # ========================================================
    # VALID DATE FILTERS
    # ========================================================

    allowed_date_ranges = {
        "all",
        "7",
        "30",
        "3m",
        "6m",
        "year",
        "custom",
    }

    if date_range not in allowed_date_ranges:
        date_range = "all"

    # ========================================================
    # CURRENT TIME
    # ========================================================

    now = timezone.now()

    # ========================================================
    # DATE FILTER STATE
    # ========================================================

    start_datetime = None
    end_datetime = None

    current_date_range = "All Time"

    # ========================================================
    # PRESET DATE FILTERS
    # ========================================================

    if date_range == "7":

        start_datetime = now - timedelta(days=7)

        current_date_range = "Last 7 Days"

    elif date_range == "30":

        start_datetime = now - timedelta(days=30)

        current_date_range = "Last 30 Days"

    elif date_range == "3m":

        start_datetime = now - timedelta(days=90)

        current_date_range = "Last 3 Months"

    elif date_range == "6m":

        start_datetime = now - timedelta(days=180)

        current_date_range = "Last 6 Months"

    elif date_range == "year":

        local_now = timezone.localtime(now)

        year_start = datetime(
            local_now.year,
            1,
            1,
        )

        start_datetime = timezone.make_aware(
            year_start,
            timezone.get_current_timezone(),
        )

        current_date_range = "This Year"

    # ========================================================
    # CUSTOM DATE RANGE
    # ========================================================

    elif date_range == "custom":

        try:

            start_date = datetime.strptime(
                start_date_value,
                "%Y-%m-%d",
            ).date()

            end_date = datetime.strptime(
                end_date_value,
                "%Y-%m-%d",
            ).date()

            if start_date > end_date:

                date_range = "all"
                start_date_value = ""
                end_date_value = ""
                current_date_range = "All Time"

            else:

                start_datetime = timezone.make_aware(
                    datetime.combine(
                        start_date,
                        datetime.min.time(),
                    ),
                    timezone.get_current_timezone(),
                )

                # End date is inclusive.
                # We use the next midnight as an exclusive boundary.
                end_datetime = timezone.make_aware(
                    datetime.combine(
                        end_date + timedelta(days=1),
                        datetime.min.time(),
                    ),
                    timezone.get_current_timezone(),
                )

                current_date_range = (
                    f"{start_date.strftime('%d %b %Y')}"
                    f" – "
                    f"{end_date.strftime('%d %b %Y')}"
                )

        except (
            TypeError,
            ValueError,
        ):

            date_range = "all"
            start_date_value = ""
            end_date_value = ""
            current_date_range = "All Time"

    # ========================================================
    # BASE ORDER QUERY
    #
    # IMPORTANT:
    # Only the currently logged-in student's orders.
    # ========================================================

    orders = (
        Order.objects
        .filter(
            user=request.user,
        )
        .prefetch_related(
            "items__batch",
        )
        .select_related(
            "payment",
            "invoice",
        )
        .order_by(
            "-created_at",
        )
    )

    # ========================================================
    # STATUS FILTER
    # ========================================================

    if current_status != "all":

        orders = orders.filter(
            status=current_status,
        )

    # ========================================================
    # DATE FILTER
    # ========================================================

    if start_datetime is not None:

        orders = orders.filter(
            created_at__gte=start_datetime,
        )

    if end_datetime is not None:

        orders = orders.filter(
            created_at__lt=end_datetime,
        )

    # ========================================================
    # SEARCH
    #
    # Search:
    #   - Order number
    #   - Batch name
    #   - Invoice number
    # ========================================================

    if search_query:

        orders = orders.filter(
            Q(
                order_number__icontains=search_query,
            )
            |
            Q(
                items__batch_name__icontains=search_query,
            )
            |
            Q(
                invoice__invoice_number__icontains=search_query,
            )
        ).distinct()

    # ========================================================
    # PAGINATION
    # ========================================================

    from django.core.paginator import Paginator

    paginator = Paginator(
        orders,
        8,
    )

    page_number = request.GET.get(
        "page",
        1,
    )

    orders_page = paginator.get_page(
        page_number,
    )

    # ========================================================
    # STATUS COUNTS
    #
    # Counts respect the selected DATE RANGE.
    #
    # They intentionally do not depend on the currently
    # selected status or search text.
    # ========================================================

    all_orders = Order.objects.filter(
        user=request.user,
    )

    if start_datetime is not None:

        all_orders = all_orders.filter(
            created_at__gte=start_datetime,
        )

    if end_datetime is not None:

        all_orders = all_orders.filter(
            created_at__lt=end_datetime,
        )

    status_counts = {
    "all": all_orders.count(),

    "paid": all_orders.filter(
        status=Order.Status.PAID,
    ).count(),

    "payment_failed": all_orders.filter(
        status=Order.Status.PAYMENT_FAILED,
    ).count(),

    "cancelled": all_orders.filter(
        status=Order.Status.CANCELLED,
    ).count(),

    "partially_refunded": all_orders.filter(
        status=Order.Status.PARTIALLY_REFUNDED,
    ).count(),

    "refunded": all_orders.filter(
        status=Order.Status.REFUNDED,
    ).count(),
    }

    # ========================================================
    # RENDER ORDER HISTORY
    # ========================================================

    return render(
        request,
        "students/order_history/order_history.html",
        {
            "orders": orders_page,

            # Search
            "search_query": search_query,

            # Status
            "current_status": current_status,

            # Date filtering
            "date_range": date_range,
            "current_date_range": current_date_range,
            "start_date": start_date_value,
            "end_date": end_date_value,

            # Counts
            "status_counts": status_counts,
        },
    )

# ============================================================
# STUDENT ORDER DETAILS
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def order_details_view(request, order_number):

    # ========================================================
    # STUDENT ACCESS
    # ========================================================

    if not is_student_user(request.user):

        messages.error(
            request,
            "Admin login is not allowed here. Please use the admin login area.",
        )

        return redirect("signin")

    # ========================================================
    # ORDER
    #
    # IMPORTANT:
    # The order must belong to the currently logged-in student.
    # ========================================================

    order = get_object_or_404(
        Order.objects.select_related(
            "payment",
            "invoice",
        ),
        order_number=order_number,
        user=request.user,
    )

    # ========================================================
    # ORDER ITEMS
    #
    # These are historical OrderItem records.
    # They represent what was stored when the order was created.
    # ========================================================

    order_items = list(
        order.items
        .select_related("batch")
        .order_by("id")
    )

    # ========================================================
    # HISTORICAL COUPON SNAPSHOTS
    #
    # IMPORTANT:
    # Never read the current Coupon/CartCoupon state for an
    # already-created order.
    #
    # OrderCoupon contains the historical coupon information
    # captured at checkout.
    # ========================================================

    order_coupons = list(
        OrderCoupon.objects
        .filter(order=order)
        .select_related("applied_batch")
        .order_by("id")
    )

    # ========================================================
    # PAYMENT
    # ========================================================

    payment = getattr(
        order,
        "payment",
        None,
    )

    # ========================================================
    # INVOICE
    # ========================================================

    invoice = getattr(
        order,
        "invoice",
        None,
    )

    # ========================================================
    # REFUNDS
    #
    # Only refunds belonging to this order are loaded.
    # ========================================================

    refunds = list(
        Refund.objects
        .filter(
            order=order,
        )
        .prefetch_related(
            "items__order_item",
        )
        .order_by(
            "-requested_at",
        )
    )

    # ========================================================
    # REFUND STATUS GROUPS
    # ========================================================

    completed_refunds = [
        refund
        for refund in refunds
        if refund.status == Refund.Status.COMPLETED
    ]

    requested_refunds = [
        refund
        for refund in refunds
        if refund.status == Refund.Status.REQUESTED
    ]

    processing_refunds = [
        refund
        for refund in refunds
        if refund.status == Refund.Status.PROCESSING
    ]

    rejected_refunds = [
        refund
        for refund in refunds
        if refund.status == Refund.Status.REJECTED
    ]

    failed_refunds = [
        refund
        for refund in refunds
        if refund.status == Refund.Status.FAILED
    ]

    # ========================================================
    # REFUND STATE FLAGS
    # ========================================================

    has_requested_refund = bool(
        requested_refunds
    )

    has_processing_refund = bool(
        processing_refunds
    )

    has_completed_refund = bool(
        completed_refunds
    )

    has_rejected_refund = bool(
        rejected_refunds
    )

    has_failed_refund = bool(
        failed_refunds
    )

    # ========================================================
    # EDITABLE REFUND
    #
    # Only REQUESTED refunds can be edited.
    #
    # PROCESSING / COMPLETED / REJECTED / FAILED refunds are
    # locked.
    # ========================================================

    editable_refund = next(
        (
            refund
            for refund in requested_refunds
        ),
        None,
    )

    refund_edit_allowed = (
        editable_refund is not None
    )

    # ========================================================
    # REFUNDED AMOUNT
    #
    # Always use the historical refunded amount.
    #
    # Do NOT recalculate this using the current batch price.
    # ========================================================

    refunded_amount = sum(
        (
            refund.refunded_amount or 0
            for refund in completed_refunds
        ),
        0,
    )

    # ========================================================
    # NET PAID
    # ========================================================

    net_paid = max(
        (order.final_amount or 0)
        - refunded_amount,
        0,
    )

    # ========================================================
    # REFUND WINDOW
    #
    # Refund is available for exactly 7 days from the
    # original order creation time.
    # ========================================================

    refund_deadline = (
        order.created_at
        + timedelta(days=7)
    )

    now = timezone.now()

    refund_window_open = (
        now <= refund_deadline
    )

    # ========================================================
    # COUPON TYPES
    #
    # Keep the raw historical type available to the template.
    # ========================================================

    coupon_types = [
        coupon.coupon_type
        for coupon in order_coupons
        if coupon.coupon_type
    ]

    # ========================================================
    # FULL ORDER REFUND CHECK
    #
    # A multi-checkout coupon means the order must be treated
    # as a full-order refund.
    #
    # Single-batch orders are also full-refund only.
    # ========================================================

    has_multi_checkout_coupon = any(
        coupon.coupon_type == "multi_checkout"
        for coupon in order_coupons
    )

    # ========================================================
    # CURRENT REFUNDABLE ORDER ITEMS
    #
    # IMPORTANT:
    # This is calculated from the refund helper.
    #
    # The helper excludes items that are already reserved by
    # REQUESTED / PROCESSING / COMPLETED refunds.
    #
    # Therefore:
    #
    # PAID
    #     -> all refundable batches are available
    #
    # PARTIALLY_REFUNDED
    #     -> only the remaining refundable batches are available
    #
    # REFUNDED
    #     -> no refundable batches remain
    # ========================================================

    refundable_order_items = []

    if (
        order.status in {
            Order.Status.PAID,
            Order.Status.PARTIALLY_REFUNDED,
        }
        and refund_window_open
    ):
        refundable_order_items = list(
            get_refundable_order_items(order)
        )

    refundable_order_item_ids = {
        item.id
        for item in refundable_order_items
    }

    refundable_item_count = len(
        refundable_order_items
    )

    # ========================================================
    # PARTIAL REFUND POSSIBILITY
    #
    # Rules:
    #
    # 1. Multi-checkout coupon
    #       -> FULL REFUND ONLY
    #
    # 2. One refundable batch
    #       -> FULL REFUND ONLY
    #
    # 3. More than one refundable batch
    #       -> PARTIAL REFUND AVAILABLE
    #
    # IMPORTANT:
    # The actual validation is still done server-side by the
    # refund helper.
    # ========================================================

    partial_refund_allowed = (
        not has_multi_checkout_coupon
        and refundable_item_count > 1
    )

    # ========================================================
    # REFUND ELIGIBILITY
    #
    # Refund is available when:
    #
    # - order is PAID or PARTIALLY_REFUNDED
    # - refund window is still open
    # - there is no currently REQUESTED refund
    # - there is no currently PROCESSING refund
    # - at least one refundable batch remains
    #
    # IMPORTANT:
    # We intentionally do NOT block PARTIALLY_REFUNDED orders
    # just because a previous refund was COMPLETED.
    #
    # This allows the student to refund remaining batches.
    # ========================================================

    refund_eligible = (
        order.status in {
            Order.Status.PAID,
            Order.Status.PARTIALLY_REFUNDED,
        }
        and refund_window_open
        and not has_requested_refund
        and not has_processing_refund
        and bool(refundable_order_items)
    )

    # ========================================================
    # ORDER STATUS LABEL
    #
    # Customer-facing order status.
    #
    # Internal PENDING / PAYMENT_PROCESSING are retained in
    # the model but are not intended as normal customer-facing
    # refund states.
    # ========================================================

    status_labels = {
        Order.Status.PENDING: "PENDING",
        Order.Status.PAYMENT_PROCESSING: "PAYMENT PROCESSING",
        Order.Status.PAID: "COMPLETED",
        Order.Status.PAYMENT_FAILED: "PAYMENT FAILED",
        Order.Status.CANCELLED: "CANCELLED",
        Order.Status.PARTIALLY_REFUNDED: "PARTIALLY REFUNDED",
        Order.Status.REFUNDED: "REFUNDED",
    }

    status_label = status_labels.get(
        order.status,
        str(order.status).replace(
            "_",
            " ",
        ).upper(),
    )

    # ========================================================
    # ORDER ITEM + PURCHASE INFORMATION
    #
    # Attach the corresponding StudentBatchPurchase to each
    # OrderItem.
    #
    # This allows the template to display whether the student's
    # access is currently ACTIVE or REFUNDED.
    # ========================================================

    purchases = {
        purchase.order_item_id: purchase
        for purchase in (
            StudentBatchPurchase.objects
            .filter(
                order=order,
                student=request.user,
            )
        )
    }

    order_item_rows = []

    for item in order_items:

        order_item_rows.append(
            {
                "item": item,
                "purchase": purchases.get(
                    item.id
                ),
            }
        )

    # ========================================================
    # COUPON SUMMARY
    #
    # These values come from the historical OrderCoupon
    # snapshots.
    # ========================================================

    coupon_discount = sum(
        (
            coupon.discount_amount or 0
            for coupon in order_coupons
        ),
        0,
    )

    coupon_count = len(
        order_coupons
    )

    # ========================================================
    # RENDER ORDER DETAILS
    # ========================================================

    return render(
        request,
        "students/order_details/order_details.html",
        {
            # ------------------------------------------------
            # ORDER
            # ------------------------------------------------

            "order": order,

            # ------------------------------------------------
            # ORDER ITEMS
            # ------------------------------------------------

            "order_items": order_item_rows,

            # ------------------------------------------------
            # PAYMENT
            # ------------------------------------------------

            "payment": payment,

            # ------------------------------------------------
            # INVOICE
            # ------------------------------------------------

            "invoice": invoice,

            # ------------------------------------------------
            # HISTORICAL COUPONS
            # ------------------------------------------------

            "order_coupons": order_coupons,
            "coupon_discount": coupon_discount,
            "coupon_count": coupon_count,
            "coupon_types": coupon_types,

            # ------------------------------------------------
            # REFUND DATA
            # ------------------------------------------------

            "refunds": refunds,
            "completed_refunds": completed_refunds,
            "refunded_amount": refunded_amount,
            "net_paid": net_paid,

            # ------------------------------------------------
            # REFUND STATUS GROUPS
            # ------------------------------------------------

            "requested_refunds": requested_refunds,
            "processing_refunds": processing_refunds,
            "rejected_refunds": rejected_refunds,
            "failed_refunds": failed_refunds,

            # ------------------------------------------------
            # REFUND STATE FLAGS
            # ------------------------------------------------

            "has_requested_refund": (
                has_requested_refund
            ),
            "has_processing_refund": (
                has_processing_refund
            ),
            "has_completed_refund": (
                has_completed_refund
            ),
            "has_rejected_refund": (
                has_rejected_refund
            ),
            "has_failed_refund": (
                has_failed_refund
            ),

            # ------------------------------------------------
            # EDITABLE REFUND
            # ------------------------------------------------

            "editable_refund": editable_refund,
            "refund_edit_allowed": (
                refund_edit_allowed
            ),

            # ------------------------------------------------
            # REFUND WINDOW
            # ------------------------------------------------

            "refund_deadline": refund_deadline,
            "refund_window_open": (
                refund_window_open
            ),
            "refund_eligible": refund_eligible,

            # ------------------------------------------------
            # REFUNDABLE ITEMS
            # ------------------------------------------------

            "refundable_order_items": (
                refundable_order_items
            ),
            "refundable_order_item_ids": (
                refundable_order_item_ids
            ),
            "refundable_item_count": (
                refundable_item_count
            ),

            # ------------------------------------------------
            # REFUND RULES
            # ------------------------------------------------

            "has_multi_checkout_coupon": (
                has_multi_checkout_coupon
            ),
            "partial_refund_allowed": (
                partial_refund_allowed
            ),

            # ------------------------------------------------
            # ORDER STATUS
            # ------------------------------------------------

            "status_label": status_label,
        },
    )


# ============================================================
# STUDENT QUIZ - START ATTEMPT
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def start_quiz_view(request, batch_id, subject_id, chapter_id, quiz_id):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )
    if profile_gate_response is not None:
        return profile_gate_response

    if not is_student_user(request.user):
        messages.error(request, "Student access required.")
        return redirect("signin")

    chapter_url = reverse(
        "my_learning_chapter",
        kwargs={
            "batch_id": batch_id,
            "subject_id": subject_id,
            "chapter_id": chapter_id,
        },
    )

    if request.method != "POST":
        return redirect(f"{chapter_url}?tab=quizzes")

    with transaction.atomic():
        purchase = get_object_or_404(
            StudentBatchPurchase.objects.select_for_update(),
            student=request.user,
            batch_id=batch_id,
            status=StudentBatchPurchase.Status.ACTIVE,
        )

        quiz = get_object_or_404(
            ChapterQuiz.objects.select_for_update().select_related(
                "chapter",
                "chapter__batch",
                "chapter__subject",
            ),
            pk=quiz_id,
            chapter_id=chapter_id,
            chapter__batch_id=purchase.batch_id,
            chapter__subject_id=subject_id,
            chapter__status="published",
            chapter__subject__subject_status="published",
            status="published",
        )

        now = timezone.now()

        # CLOSE EXPIRED ATTEMPTS FIRST
        QuizAttempt.objects.filter(
            student=request.user,
            quiz=quiz,
            status=QuizAttempt.Status.IN_PROGRESS,
            expires_at__lte=now,
        ).update(
            status=QuizAttempt.Status.TIMED_OUT,
            submitted_at=now,
            score=0,
        )

        # RESUME AN ACTIVE ATTEMPT WITHOUT RESETTING ITS TIMER
        active_attempt = (
            QuizAttempt.objects.filter(
                student=request.user,
                quiz=quiz,
                status=QuizAttempt.Status.IN_PROGRESS,
                expires_at__gt=now,
            )
            .order_by("-started_at", "-pk")
            .first()
        )
        if active_attempt:
            return redirect(
                f"{chapter_url}?attempt={active_attempt.pk}&tab=quizzes"
            )

        # VALIDATE QUIZ SETTINGS
        if quiz.maximum_attempts < 1 or quiz.answering_time < 1:
            messages.error(
                request,
                "This quiz has invalid attempt or timing settings.",
            )
            return redirect(f"{chapter_url}?tab=quizzes")

        # SUBMITTED AND TIMED_OUT ATTEMPTS BOTH CONSUME THE LIMIT
        attempts_used = QuizAttempt.objects.filter(
            student=request.user,
            quiz=quiz,
            status__in=[
                QuizAttempt.Status.SUBMITTED,
                QuizAttempt.Status.TIMED_OUT,
            ],
        ).count()

        if attempts_used >= quiz.maximum_attempts:
            messages.error(
                request,
                "You have used all available attempts for this quiz.",
            )
            return redirect(f"{chapter_url}?tab=quizzes")

        # LOAD AND VALIDATE QUESTIONS
        questions = list(
            QuizQuestion.objects.filter(quiz=quiz)
            .prefetch_related("options")
            .order_by("pk")
        )

        if not questions:
            messages.error(
                request,
                "This quiz does not have any questions yet.",
            )
            return redirect(f"{chapter_url}?tab=quizzes")

        question_data = []
        for question in questions:
            options = list(question.options.all())
            correct_options = [
                option for option in options if option.is_correct
            ]

            if len(options) != 4 or len(correct_options) != 1:
                messages.error(
                    request,
                    "This quiz contains an incomplete question. "
                    "Please contact your teacher.",
                )
                return redirect(f"{chapter_url}?tab=quizzes")

            question_data.append(
                {
                    "question": question,
                    "options": options,
                    "correct_option": correct_options[0],
                }
            )

        # INTERNAL ATTEMPT RECORD NUMBER; NOT THE ATTEMPTS-USED COUNT
        previous_attempt_records = QuizAttempt.objects.filter(
            student=request.user,
            quiz=quiz,
        ).count()

        # CREATE THE NEW ATTEMPT
        attempt = QuizAttempt.objects.create(
            student=request.user,
            quiz=quiz,
            quiz_title_snapshot=quiz.quiz_name,
            quiz_content_version_snapshot=quiz.content_version,
            attempt_number=previous_attempt_records + 1,
            answering_time_minutes_snapshot=quiz.answering_time,
            maximum_attempts_snapshot=quiz.maximum_attempts,
            marks_per_question_snapshot=quiz.marks_per_question,
            maximum_marks=len(question_data) * quiz.marks_per_question,
            expires_at=now + timedelta(minutes=quiz.answering_time),
        )

        # CREATE QUESTION AND OPTION SNAPSHOTS
        answer_snapshots = []
        for item in question_data:
            question = item["question"]
            options = item["options"]
            correct_option = item["correct_option"]

            answer_snapshots.append(
                QuizAttemptAnswer(
                    attempt=attempt,
                    question=question,
                    question_snapshot_key=str(question.pk),
                    question_text_snapshot=question.question_text,
                    options_snapshot=[
                        {
                            "label": option.option_label,
                            "text": option.option_text,
                        }
                        for option in options
                    ],
                    correct_option_label_snapshot=correct_option.option_label,
                )
            )

        QuizAttemptAnswer.objects.bulk_create(answer_snapshots)

    return redirect(
        f"{chapter_url}?attempt={attempt.pk}&tab=quizzes"
    )


# ============================================================
# STUDENT QUIZ - SAVE INDIVIDUAL ANSWER
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def student_quiz_answer_save_view(request, attempt_id, answer_id):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=True,
    )
    if profile_gate_response is not None:
        return profile_gate_response


    if request.method != "POST":
        return JsonResponse(
            {
                "success": False,
                "message": "Only POST requests are allowed.",
            },
            status=405,
        )

    if not is_student_user(request.user):
        return JsonResponse(
            {
                "success": False,
                "message": "Student access required.",
            },
            status=403,
        )

    selected_label = (
        request.POST.get("selected_option")
        or request.POST.get("selected_option_label")
        or request.POST.get("option_label")
        or ""
    ).strip().upper()

    if not selected_label:
        return JsonResponse(
            {
                "success": False,
                "message": "Please select an answer.",
            },
            status=400,
        )

    with transaction.atomic():

        attempt = (
            QuizAttempt.objects
            .select_for_update()
            .filter(
                pk=attempt_id,
                student=request.user,
            )
            .first()
        )

        if attempt is None:
            return JsonResponse(
                {
                    "success": False,
                    "message": "Quiz attempt not found.",
                },
                status=404,
            )

        if attempt.status != QuizAttempt.Status.IN_PROGRESS:
            return JsonResponse(
                {
                    "success": False,
                    "message": "This quiz attempt is already closed.",
                },
                status=400,
            )

        now = timezone.now()

        if now >= attempt.expires_at:
            return JsonResponse(
                {
                    "success": False,
                    "time_expired": True,
                    "message": "Your quiz time has expired.",
                },
                status=400,
            )

        answer = (
            QuizAttemptAnswer.objects
            .select_for_update()
            .filter(
                pk=answer_id,
                attempt=attempt,
            )
            .first()
        )

        if answer is None:
            return JsonResponse(
                {
                    "success": False,
                    "message": "Question answer record not found.",
                },
                status=404,
            )

        # A previously saved answer cannot be changed.
        if answer.selected_option_label:
            return JsonResponse(
                {
                    "success": True,
                    "locked": True,
                    "selected_option": answer.selected_option_label,
                    "message": "This answer is already saved.",
                }
            )

        selected_option = next(
            (
                option
                for option in (answer.options_snapshot or [])
                if str(option.get("label", "")).strip().upper()
                == selected_label
            ),
            None,
        )

        if selected_option is None:
            return JsonResponse(
                {
                    "success": False,
                    "message": "Invalid answer option.",
                },
                status=400,
            )

        answer.selected_option_label = selected_label
        answer.selected_option_text_snapshot = selected_option.get(
            "text", ""
        )
        answer.answered_at = now

        answer.save(
            update_fields=[
                "selected_option_label",
                "selected_option_text_snapshot",
                "answered_at",
                "updated_at",
            ]
        )

    return JsonResponse(
        {
            "success": True,
            "locked": True,
            "selected_option": selected_label,
            "message": "Answer saved successfully.",
        }
    )


# ============================================================
# STUDENT QUIZ - TAKE AND SUBMIT
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def student_quiz_take_view(request, attempt_id):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )
    if profile_gate_response is not None:
        return profile_gate_response

    if not is_student_user(request.user):
        messages.error(request, "Student access required.")
        return redirect("signin")

    attempt = get_object_or_404(
        QuizAttempt.objects.select_related("quiz", "quiz__chapter"),
        pk=attempt_id,
        student=request.user,
    )

    if attempt.quiz is None:
        messages.error(
            request,
            "This quiz is no longer available. Your attempt record has been retained.",
        )
        return redirect("my_learning")

    chapter = attempt.quiz.chapter
    get_object_or_404(
        StudentBatchPurchase,
        student=request.user,
        batch_id=chapter.batch_id,
        status=StudentBatchPurchase.Status.ACTIVE,
    )

    chapter_url = reverse(
        "my_learning_chapter",
        kwargs={
            "batch_id": chapter.batch_id,
            "subject_id": chapter.subject_id,
            "chapter_id": chapter.pk,
        },
    )

    if request.method != "POST":
        return redirect(
            f"{chapter_url}?attempt={attempt.pk}&tab=quizzes"
        )

    with transaction.atomic():
        # Lock only the QuizAttempt row. Do not combine select_for_update()
        # with nullable quiz/chapter joins: PostgreSQL rejects FOR UPDATE on
        # the nullable side of an outer join.
        locked_attempt = get_object_or_404(
            QuizAttempt.objects.select_for_update(),
            pk=attempt.pk,
            student=request.user,
        )

        if locked_attempt.status != QuizAttempt.Status.IN_PROGRESS:
            return redirect(
                f"{chapter_url}?attempt={locked_attempt.pk}&tab=quizzes"
            )

        submitted_at = timezone.now()
        has_expired = submitted_at >= locked_attempt.expires_at
        answers = list(
            locked_attempt.answers.select_for_update().all().order_by("pk")
        )
        score = 0

        # Grade the final POST even if it arrived just after the deadline.
        # The attempt is marked timed_out, but submitted selections are retained.
        for answer in answers:
            selected_label = request.POST.get(
                f"answer_{answer.pk}",
                "",
            ).strip().upper()

            allowed_labels = {
                str(option.get("label", "")).upper()
                for option in (answer.options_snapshot or [])
            }
            if selected_label not in allowed_labels:
                selected_label = ""

            selected_text = ""
            for option in (answer.options_snapshot or []):
                if str(option.get("label", "")).upper() == selected_label:
                    selected_text = option.get("text", "")
                    break

            is_correct = (
                bool(selected_label)
                and selected_label
                == str(answer.correct_option_label_snapshot or "").upper()
            )
            marks_awarded = (
                locked_attempt.marks_per_question_snapshot
                if is_correct
                else 0
            )

            answer.selected_option_label = selected_label
            answer.selected_option_text_snapshot = selected_text
            answer.answered_at = submitted_at if selected_label else None
            answer.is_correct = is_correct
            answer.marks_awarded = marks_awarded
            answer.save(
                update_fields=[
                    "selected_option_label",
                    "selected_option_text_snapshot",
                    "answered_at",
                    "is_correct",
                    "marks_awarded",
                    "updated_at",
                ]
            )
            score += marks_awarded

        locked_attempt.status = (
            QuizAttempt.Status.TIMED_OUT
            if has_expired
            else QuizAttempt.Status.SUBMITTED
        )
        locked_attempt.score = score
        locked_attempt.submitted_at = submitted_at
        locked_attempt.save(
            update_fields=[
                "status",
                "score",
                "submitted_at",
                "updated_at",
            ]
        )

    return redirect(
        f"{chapter_url}?attempt={attempt.pk}&tab=quizzes"
    )


# ============================================================
# STUDENT QUIZ - RESULT
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def student_quiz_result_view(request, attempt_id):
    profile_gate_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )
    if profile_gate_response is not None:
        return profile_gate_response

    if not is_student_user(request.user):
        messages.error(request, "Student access required.")
        return redirect("signin")

    attempt = get_object_or_404(
        QuizAttempt.objects.select_related("quiz", "quiz__chapter"),
        pk=attempt_id,
        student=request.user,
    )

    if attempt.quiz is None:
        messages.error(
            request,
            "This quiz is no longer available. Your attempt record has been retained.",
        )
        return redirect("my_learning")

    chapter = attempt.quiz.chapter
    get_object_or_404(
        StudentBatchPurchase,
        student=request.user,
        batch_id=chapter.batch_id,
        status=StudentBatchPurchase.Status.ACTIVE,
    )

    chapter_url = reverse(
        "my_learning_chapter",
        kwargs={
            "batch_id": chapter.batch_id,
            "subject_id": chapter.subject_id,
            "chapter_id": chapter.pk,
        },
    )
    return redirect(
        f"{chapter_url}?attempt={attempt.pk}&tab=quizzes"
    )

# ============================================================
# STUDENT FAQ & HELP VIDEOS
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def student_help_videos_view(request):

    # --------------------------------------------------------
    # STUDENT ACCESS VALIDATION
    # --------------------------------------------------------

    if not is_student_user(request.user):
        messages.error(
            request,
            "Student access required.",
        )
        return redirect("signin")

    # --------------------------------------------------------
    # PUBLISHED VIDEOS FOR STUDENTS
    # --------------------------------------------------------

    videos = FAQVideo.objects.filter(
        status="published",
        audience__in=("students", "both"),
    ).order_by(
        "display_order",
        "-created_at",
        "-pk",
    )

    # --------------------------------------------------------
    # SEARCH
    # --------------------------------------------------------

    search_query = request.GET.get(
        "q",
        "",
    ).strip()

    if search_query:
        videos = videos.filter(
            Q(title__icontains=search_query)
            | Q(description__icontains=search_query)
        )

    # --------------------------------------------------------
    # CATEGORY FILTER
    # --------------------------------------------------------

    selected_category = request.GET.get(
        "category",
        "",
    ).strip()

    category_choices = FAQVideo.CATEGORY_CHOICES

    allowed_categories = {
        value
        for value, label in category_choices
    }

    if selected_category in allowed_categories:
        videos = videos.filter(
            category=selected_category,
        )
    else:
        selected_category = ""

    # --------------------------------------------------------
    # PAGINATION
    # --------------------------------------------------------

    paginator = Paginator(
        videos,
        12,
    )

    page_obj = paginator.get_page(
        request.GET.get("page"),
    )

    # --------------------------------------------------------
    # RENDER PAGE
    # --------------------------------------------------------

    return render(
        request,
        "students/support/help_videos.html",
        {
            "videos": page_obj.object_list,
            "page_obj": page_obj,
            "search_query": search_query,
            "selected_category": selected_category,
            "category_choices": category_choices,
        },
    )

# ============================================================
# STUDENT MY TIMETABLE
# ============================================================

@login_required(login_url="signin")
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def student_timetable_view(request):
    """Read-only weekly timetable with a separate today-only summary."""
    if not is_student_user(request.user):
        messages.error(
            request,
            "Student access required. Please use the student login area.",
        )
        return redirect("signin")

    purchased_batches = Batch.objects.filter(
        student_purchases__student=request.user,
        student_purchases__status=StudentBatchPurchase.Status.ACTIVE,
    ).distinct().order_by("batch_name")

    selected_batch_id = (request.GET.get("batch") or "").strip()
    selected_batch = None
    if selected_batch_id:
        selected_batch = purchased_batches.filter(pk=selected_batch_id).first()
    if selected_batch is None:
        selected_batch = purchased_batches.first()

    today = timezone.localdate()
    requested_date = request.GET.get("week", "").strip()
    week_date = today
    if requested_date:
        parsed = parse_date(requested_date)
        if parsed:
            week_date = parsed

    week_start = week_date
    week_end = week_start + timedelta(days=7)
    days = [week_start + timedelta(days=offset) for offset in range(7)]
    current_tz = timezone.get_current_timezone()

    week_start_dt = timezone.make_aware(
        datetime.combine(week_start, datetime.min.time()), current_tz
    )
    week_end_dt = timezone.make_aware(
        datetime.combine(week_end, datetime.min.time()), current_tz
    )
    today_start_dt = timezone.make_aware(
        datetime.combine(today, datetime.min.time()), current_tz
    )
    tomorrow_start_dt = timezone.make_aware(
        datetime.combine(today + timedelta(days=1), datetime.min.time()),
        current_tz,
    )
    now = timezone.now()

    def get_display_status(live_class):
        if live_class.status == "cancelled":
            return "cancelled"
        if live_class.status == "no_show":
            return "no_show"
        if live_class.status == "completed" or live_class.actual_end_at:
            return "completed"
        if (
            live_class.actual_start_at
            and live_class.actual_start_at <= now
            and not live_class.actual_end_at
        ):
            return "live"
        return "upcoming"

    classes = []
    counts = {
        "total": 0,
        "upcoming": 0,
        "live": 0,
        "completed": 0,
        "cancelled": 0,
    }

    if selected_batch:
        base_qs = LiveClass.objects.filter(batch=selected_batch).select_related(
            "batch", "subject", "chapter", "teacher"
        )

        weekly_classes = base_qs.filter(
            start_at__lt=week_end_dt,
            end_at__gt=week_start_dt,
        ).order_by("start_at", "pk")

        for live_class in weekly_classes:
            live_class.display_status = get_display_status(live_class)
            live_class.local_start = timezone.localtime(live_class.start_at)
            live_class.local_end = timezone.localtime(live_class.end_at)
            live_class.duration_minutes = max(
                1,
                int(
                    (live_class.end_at - live_class.start_at).total_seconds()
                    // 60
                ),
            )
            classes.append(live_class)

        # Daily summary is independent of the week selected in the calendar.
        # It counts sessions whose scheduled start date is today.
        todays_classes = base_qs.filter(
            start_at__gte=today_start_dt,
            start_at__lt=tomorrow_start_dt,
        ).order_by("start_at", "pk")

        for live_class in todays_classes:
            display_status = get_display_status(live_class)
            counts["total"] += 1
            if display_status == "upcoming":
                counts["upcoming"] += 1
            elif display_status == "live":
                counts["live"] += 1
            elif display_status == "completed":
                counts["completed"] += 1
            elif display_status in {"cancelled", "no_show"}:
                counts["cancelled"] += 1

    context = {
        "purchased_batches": purchased_batches,
        "selected_batch": selected_batch,
        "selected_batch_id": str(selected_batch.pk) if selected_batch else "",
        "days": days,
        "week_start": week_start,
        "week_end": week_end - timedelta(days=1),
        "previous_week": week_start - timedelta(days=7),
        "next_week": week_start + timedelta(days=7),
        "today": today,
        "classes": classes,
        "class_counts": counts,
        "time_slots": range(5, 24),
    }
    return render(
        request,
        "students/live_classes/student_timetable.html",
        context,
    )


# ============================================================
# STUDENT - TODAY'S LIVE SCHEDULES
# ============================================================

@login_required(login_url="signin")
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def student_today_live_schedules_view(request):
    """Show today's live and upcoming sessions across active purchases."""

    if not is_student_user(request.user):
        messages.error(
            request,
            "Student access required. Please use the student login area.",
        )
        return redirect("signin")

    today = timezone.localdate()
    current_tz = timezone.get_current_timezone()
    today_start = timezone.make_aware(
        datetime.combine(today, datetime.min.time()),
        current_tz,
    )
    tomorrow_start = timezone.make_aware(
        datetime.combine(today + timedelta(days=1), datetime.min.time()),
        current_tz,
    )
    now = timezone.now()

    # Only batches with an ACTIVE purchase belonging to this student.
    active_batch_ids = StudentBatchPurchase.objects.filter(
        student=request.user,
        status=StudentBatchPurchase.Status.ACTIVE,
    ).values_list("batch_id", flat=True).distinct()

    todays_classes = list(
        LiveClass.objects.filter(
            batch_id__in=active_batch_ids,
            start_at__gte=today_start,
            start_at__lt=tomorrow_start,
        ).select_related(
            "batch",
            "subject",
            "chapter",
            "teacher",
        ).order_by("start_at", "pk")
    )

    counts = {
        "total": 0,
        "live": 0,
        "upcoming": 0,
        "completed": 0,
    }
    schedule_cards = []

    for live_class in todays_classes:
        # Cancelled and No Show sessions are intentionally excluded from
        # the four agreed summary counts and from the schedule card grid.
        if live_class.status in {"cancelled", "no_show"}:
            continue

        if live_class.status == "completed" or live_class.actual_end_at:
            display_status = "completed"
        elif (
            live_class.actual_start_at
            and live_class.actual_start_at <= now
            and not live_class.actual_end_at
        ):
            display_status = "live"
        else:
            # Reaching the scheduled start time does not start a class.
            # Only the existing Admin/Teacher start action sets actual_start_at.
            display_status = "upcoming"

        counts["total"] += 1
        counts[display_status] += 1

        live_class.display_status = display_status
        live_class.local_start = timezone.localtime(live_class.start_at)
        live_class.local_end = timezone.localtime(live_class.end_at)
        live_class.duration_minutes = max(
            1,
            int((live_class.end_at - live_class.start_at).total_seconds() // 60),
        )
        if live_class.duration_minutes >= 60:
            hours, minutes = divmod(live_class.duration_minutes, 60)
            live_class.duration_display = (
                f"{hours} hr" if not minutes else f"{hours} hr {minutes} min"
            )
        else:
            live_class.duration_display = f"{live_class.duration_minutes} min"

        # Use the Admin-managed subject thumbnail. Fall back to the batch
        # thumbnail if the subject image is unavailable.
        live_class.card_thumbnail_url = ""
        try:
            if live_class.subject.subject_thumbnail:
                live_class.card_thumbnail_url = live_class.subject.subject_thumbnail.url
        except (AttributeError, ValueError):
            pass
        if not live_class.card_thumbnail_url:
            try:
                if live_class.batch.batch_thumbnail:
                    live_class.card_thumbnail_url = live_class.batch.batch_thumbnail.url
            except (AttributeError, ValueError):
                pass

        live_class.teacher_display_name = (
            getattr(live_class.teacher, "full_name", "")
            or getattr(getattr(live_class.teacher, "user", None), "get_full_name", lambda: "")()
            or getattr(getattr(live_class.teacher, "user", None), "username", "")
            or "Teacher"
        )

        # The supplied LiveClass model stores provider + room identifiers,
        # but the supplied project has no student join URL/endpoint builder.
        # Keep the action unavailable until the real meeting integration exists.
        live_class.student_join_url = ""
        live_class.student_can_join = False

        # Completed sessions contribute to the count only. The card grid
        # contains today's Live Now and Upcoming sessions.
        if display_status in {"live", "upcoming"}:
            schedule_cards.append(live_class)

    # Live sessions first; upcoming sessions then follow by nearest start time.
    schedule_cards.sort(
        key=lambda item: (
            0 if item.display_status == "live" else 1,
            item.start_at,
            item.pk,
        )
    )

    return render(
        request,
        "students/live_classes/today_live_schedules.html",
        {
            "today": today,
            "counts": counts,
            "schedule_cards": schedule_cards,
        },
    )
    

# ============================================================
# STUDENT - MY TEACHERS
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def student_my_teachers_view(request):
    """
    Display unique teachers assigned to the student's
    active purchased batches.
    """

    if not is_student_user(request.user):
        messages.error(
            request,
            "Student access required.",
        )
        return redirect("signin")

    # --------------------------------------------------------
    # 1. FETCH ACTIVE PURCHASED BATCHES
    # --------------------------------------------------------

    purchased_batches = list(
        StudentBatchPurchase.objects.filter(
            student=request.user,
            status=StudentBatchPurchase.Status.ACTIVE,
        )
        .select_related("batch")
        .order_by("-purchased_at")
    )

    batch_ids = list({
        purchase.batch_id
        for purchase in purchased_batches
    })

    if not batch_ids:
        return render(
            request,
            "students/teachers/my_teachers.html",
            {
                "teachers": [],
                "total_teachers": 0,
                "total_batches": 0,
                "total_subjects": 0,
            },
        )

    # --------------------------------------------------------
    # 2. FETCH VALID ACTIVE TEACHER-BATCH ASSIGNMENTS
    # --------------------------------------------------------

    batch_assignments = list(
        TeacherBatch.objects.filter(
            batch_id__in=batch_ids,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        )
        .select_related(
            "teacher",
            "teacher__user",
            "batch",
        )
        .order_by(
            "teacher__full_name",
            "batch__batch_name",
        )
    )

    # Group each unique teacher across all purchased batches.
    teacher_map = {}

    for assignment in batch_assignments:
        teacher = assignment.teacher

        if teacher.pk not in teacher_map:
            teacher_map[teacher.pk] = {
                "teacher": teacher,
                "batches": {},
                "subjects": {},
            }

        teacher_map[teacher.pk]["batches"][
            assignment.batch_id
        ] = assignment.batch

    # --------------------------------------------------------
    # 3. FETCH ACTIVE SUBJECT ASSIGNMENTS
    # --------------------------------------------------------

    subject_assignments = (
        TeacherSubject.objects.filter(
            batch_id__in=batch_ids,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        )
        .select_related(
            "teacher",
            "batch",
            "subject",
        )
        .order_by(
            "subject__subject_name",
            "batch__batch_name",
        )
    )

    valid_teacher_batch_pairs = {
        (
            assignment.teacher_id,
            assignment.batch_id,
        )
        for assignment in batch_assignments
    }

    total_subject_ids = set()

    for assignment in subject_assignments:
        pair = (
            assignment.teacher_id,
            assignment.batch_id,
        )

        # A subject is visible only when the teacher also has
        # an active assignment to that exact purchased batch.
        if pair not in valid_teacher_batch_pairs:
            continue

        teacher_data = teacher_map.get(
            assignment.teacher_id
        )

        if not teacher_data:
            continue

        teacher_data["subjects"][
            (
                assignment.batch_id,
                assignment.subject_id,
            )
        ] = {
            "subject": assignment.subject,
            "batch": assignment.batch,
        }

        total_subject_ids.add(assignment.subject_id)

    # --------------------------------------------------------
    # 4. PREPARE UNIQUE TEACHER CARDS
    # --------------------------------------------------------

    teachers = []

    for teacher_id, teacher_data in teacher_map.items():
        teacher = teacher_data["teacher"]

        teacher.student_batches = sorted(
            teacher_data["batches"].values(),
            key=lambda batch: batch.batch_name.lower(),
        )

        teacher.student_subject_assignments = sorted(
            teacher_data["subjects"].values(),
            key=lambda item: (
                item["subject"].subject_name.lower(),
                item["batch"].batch_name.lower(),
            ),
        )

        # Unique subjects for the card display.
        unique_subjects = {}

        for item in teacher.student_subject_assignments:
            subject = item["subject"]
            unique_subjects[subject.pk] = subject

        teacher.student_subjects = sorted(
            unique_subjects.values(),
            key=lambda subject: subject.subject_name.lower(),
        )

        teacher.student_batch_count = len(
            teacher.student_batches
        )

        teacher.student_subject_count = len(
            teacher.student_subjects
        )

        teachers.append(teacher)

    teachers.sort(
        key=lambda teacher: teacher.full_name.lower()
    )

    # --------------------------------------------------------
    # 5. RENDER MY TEACHERS
    # --------------------------------------------------------

    return render(
        request,
        "students/teachers/my_teachers.html",
        {
            "teachers": teachers,
            "total_teachers": len(teachers),
            "total_batches": len(batch_ids),
            "total_subjects": len(total_subject_ids),
        },
    )


# ============================================================
# STUDENT - TEACHER PROFILE
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def student_teacher_profile_view(request, teacher_id):
    """
    Allow a student to view a teacher profile only when
    the teacher is actively assigned to one of their
    active purchased batches.
    """

    if not is_student_user(request.user):
        messages.error(
            request,
            "Student access required.",
        )
        return redirect("signin")

    # --------------------------------------------------------
    # 1. GET THE STUDENT'S ACTIVE PURCHASED BATCHES
    # --------------------------------------------------------

    batch_ids = list(
        StudentBatchPurchase.objects.filter(
            student=request.user,
            status=StudentBatchPurchase.Status.ACTIVE,
        ).values_list(
            "batch_id",
            flat=True,
        ).distinct()
    )

    if not batch_ids:
        messages.error(
            request,
            "You do not have any active purchased batches.",
        )
        return redirect("student_my_teachers")

    # --------------------------------------------------------
    # 2. VERIFY TEACHER ACCESS
    # --------------------------------------------------------

    teacher = get_object_or_404(
        Teacher.objects.filter(
            pk=teacher_id,
            is_blocked=False,
            user__is_active=True,
            assigned_batches__batch_id__in=batch_ids,
            assigned_batches__is_active=True,
        )
        .distinct()
        .select_related("user")
    )

    # --------------------------------------------------------
    # 3. FETCH ONLY THE STUDENT'S RELEVANT BATCHES
    # --------------------------------------------------------

    teacher_batches = list(
        TeacherBatch.objects.filter(
            teacher=teacher,
            batch_id__in=batch_ids,
            is_active=True,
        )
        .select_related("batch")
        .order_by("batch__batch_name")
    )

    assigned_batches = [
        assignment.batch
        for assignment in teacher_batches
    ]

    # --------------------------------------------------------
    # 4. FETCH ACTIVE SUBJECT ASSIGNMENTS
    # --------------------------------------------------------

    subject_assignments = list(
        TeacherSubject.objects.filter(
            teacher=teacher,
            batch_id__in=batch_ids,
            is_active=True,
            batch__assigned_teachers__teacher=teacher,
            batch__assigned_teachers__is_active=True,
        )
        .select_related(
            "batch",
            "subject",
        )
        .order_by(
            "batch__batch_name",
            "subject__subject_name",
        )
        .distinct()
    )

    # --------------------------------------------------------
    # 5. PREPARE SUBJECT INFORMATION
    # --------------------------------------------------------

    subjects_by_batch = {}

    for assignment in subject_assignments:
        subjects_by_batch.setdefault(
            assignment.batch_id,
            [],
        ).append(assignment.subject)

    for batch in assigned_batches:
        batch.student_teacher_subjects = (
            subjects_by_batch.get(batch.pk, [])
        )

    unique_subjects = {
        assignment.subject_id: assignment.subject
        for assignment in subject_assignments
    }

    # --------------------------------------------------------
    # 6. RENDER TEACHER PROFILE
    # --------------------------------------------------------

    return render(
        request,
        "students/teachers/teacher_profile.html",
        {
            "teacher": teacher,
            "assigned_batches": assigned_batches,
            "subject_assignments": subject_assignments,
            "unique_subjects": sorted(
                unique_subjects.values(),
                key=lambda subject: (
                    subject.subject_name.lower()
                ),
            ),
            "total_batches": len(assigned_batches),
            "total_subjects": len(unique_subjects),
        },
    )

# ============================================================
# STUDENT MY PROFILE
# ============================================================
# My Profile is deliberately additive: existing student features above remain
# unchanged. Account email and primary phone are managed only in Settings.


def _my_profile_get_or_create(user):
    """Return the student's profile, creating its student ID when necessary."""
    from .signals import generate_neo_student_id

    profile, _created = StudentProfile.objects.get_or_create(
        user=user,
        defaults={"neo_student_id": generate_neo_student_id()},
    )
    return profile


def _my_profile_clean_text(post_data, field_name, label, max_length,
                           required=False):
    """Normalize a text value and return (value, error)."""
    value = " ".join(post_data.get(field_name, "").split())
    if required and not value:
        return value, f"{label} is required."
    if len(value) > max_length:
        return value, f"{label} cannot exceed {max_length} characters."
    return value, None


def _my_profile_valid_indian_phone(value, label, required=False):
    """Validate an Indian mobile number; shared family numbers are allowed."""
    if not value:
        return f"{label} is required." if required else None
    if not re.fullmatch(r"[6-9]\d{9}", value):
        return (
            f"Enter a valid 10-digit Indian mobile number for {label}, "
            "starting with 6, 7, 8, or 9."
        )
    return None


def _my_profile_is_complete(profile, user):
    """Return whether all agreed first-completion requirements are present."""
    full_name = " ".join(
        part for part in (user.first_name, user.last_name) if part
    ).strip()
    required_values = (
        full_name,
        user.email,
        profile.gender,
        profile.identity_photo,
        profile.guardian_full_name,
        profile.guardian_relationship,
        profile.guardian_phone,
        profile.guardian_email,
        profile.study_work_status,
        profile.address_house_street,
        profile.address_locality,
        profile.address_city,
        profile.address_district,
        profile.address_state,
        profile.address_pin_code,
        profile.address_country,
    )
    return all(str(value or "").strip() for value in required_values)


def _my_profile_completion_percent(profile, user):
    """Calculate progress from the 16 mandatory profile values."""
    if profile.profile_completed:
        return 100

    full_name = " ".join(
        part for part in (user.first_name, user.last_name) if part
    ).strip()
    required_values = (
        full_name,
        user.email,
        profile.gender,
        profile.identity_photo,
        profile.guardian_full_name,
        profile.guardian_relationship,
        profile.guardian_phone,
        profile.guardian_email,
        profile.study_work_status,
        profile.address_house_street,
        profile.address_locality,
        profile.address_city,
        profile.address_district,
        profile.address_state,
        profile.address_pin_code,
        profile.address_country,
    )
    completed = sum(bool(str(value or "").strip()) for value in required_values)
    return round((completed / len(required_values)) * 100)


def _my_profile_upload_identity_photo(uploaded_file):
    """Validate and upload a separate identity photo; never touch the avatar."""
    from PIL import Image, UnidentifiedImageError
    import cloudinary.uploader

    if not uploaded_file:
        return None, "Please select your student identity photo."

    if uploaded_file.size > 5 * 1024 * 1024:
        return None, "Identity photo must be 5 MB or smaller."

    extension = (
        "." + uploaded_file.name.rsplit(".", 1)[-1].lower()
        if "." in uploaded_file.name else ""
    )
    if extension not in {".jpg", ".jpeg", ".png"}:
        return None, "Choose a JPG or PNG identity photo."

    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as image:
            image_format = image.format
            width, height = image.size
            image.verify()
        if image_format not in {"JPEG", "PNG"}:
            return None, "Choose a valid JPG or PNG identity photo."
        if width < 200 or height < 200:
            return None, "Identity photo must be at least 200 × 200 pixels."
        uploaded_file.seek(0)
    except (UnidentifiedImageError, OSError, ValueError):
        return None, "The identity photo is invalid or could not be opened."

    try:
        result = cloudinary.uploader.upload(
            uploaded_file,
            folder="neolearn_student_identity",
            resource_type="image",
            allowed_formats=["jpg", "jpeg", "png"],
            use_filename=False,
            unique_filename=True,
        )
        secure_url = result.get("secure_url")
        public_id = result.get("public_id")
        if not secure_url or not public_id:
            if public_id:
                try:
                    cloudinary.uploader.destroy(public_id)
                except Exception:
                    pass
            return None, "Cloudinary did not return a valid identity photo."
        return {"url": secure_url, "public_id": public_id}, None
    except Exception:
        return None, (
            "Your identity photo could not be uploaded. Please try again."
        )


@login_required(login_url="signin")
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def student_my_profile_view(request):
    """Display and independently save the five My Profile sections."""
    from datetime import date
    from django.core.validators import validate_email
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from django.utils.dateparse import parse_date
    import cloudinary.uploader

    if not is_student_user(request.user):
        messages.error(
            request,
            "Student access required. Please use the student login area.",
        )
        return redirect("signin")

    profile = _my_profile_get_or_create(request.user)

    def page_context(reopen_section="", form_data=None):
        full_name = " ".join(
            part for part in (request.user.first_name, request.user.last_name)
            if part
        ).strip()
        return {
            "profile": profile,
            "full_name": full_name,
            "email": request.user.email,
            "username": request.user.username,
            "reopen_section": reopen_section,
            "profile_form_data": form_data or {},
            "profile_completed": profile.profile_completed,
            "profile_completion_percent": _my_profile_completion_percent(
                profile, request.user
            ),
        }

    if request.method == "POST":
        section = request.POST.get("section", "").strip().lower()
        allowed_sections = {
            "personal", "guardian", "study_work", "address", "learning"
        }
        if section not in allowed_sections:
            messages.error(request, "Invalid profile section. Please try again.")
            return redirect("student_my_profile")

        errors = []
        changed_fields = []
        form_data = request.POST.dict()
        old_identity_public_id = profile.identity_photo_public_id
        new_identity_photo = None

        # ----------------------------------------------------
        # 1. PERSONAL INFORMATION
        # ----------------------------------------------------
        if section == "personal":
            full_name, error = _my_profile_clean_text(
                request.POST, "full_name", "Full name", 150, required=True
            )
            if error:
                errors.append(error)

            # Email and primary phone are displayed read-only here. Reject
            # attempts to change them; their updates belong in Settings.
            posted_email = request.POST.get("email")
            if posted_email is not None and posted_email.strip() != request.user.email:
                errors.append(
                    "Email is managed in Settings and cannot be changed here."
                )

            posted_phone = request.POST.get("phone")
            if posted_phone is not None and posted_phone.strip() != profile.phone:
                errors.append(
                    "Primary phone is managed in Settings and cannot be changed here."
                )

            alternate_phone = request.POST.get("alternate_phone", "").strip()
            if len(alternate_phone) > 20:
                errors.append("Alternate phone cannot exceed 20 characters.")
            elif alternate_phone and not re.fullmatch(r"[0-9+\-\s()]{7,20}", alternate_phone):
                errors.append("Enter a valid alternate phone number.")

            gender = request.POST.get("gender", "").strip().lower()
            valid_genders = {
                choice[0] for choice in StudentProfile.Gender.choices
            }
            if gender not in valid_genders:
                errors.append("Please select a valid gender option.")

            dob_raw = request.POST.get("date_of_birth", "").strip()
            date_of_birth = None
            if dob_raw:
                date_of_birth = parse_date(dob_raw)
                if not date_of_birth:
                    errors.append("Enter a valid date of birth.")
                elif date_of_birth > date.today():
                    errors.append("Date of birth cannot be in the future.")

            identity_file = request.FILES.get("identity_photo")
            if identity_file:
                upload_result, upload_error = _my_profile_upload_identity_photo(
                    identity_file
                )
                if upload_error:
                    errors.append(upload_error)
                else:
                    new_identity_photo = upload_result
            elif not profile.identity_photo:
                errors.append("Please upload your student identity photo.")

            if not errors:
                name_parts = full_name.split(" ", 1)
                try:
                    with transaction.atomic():
                        request.user.first_name = name_parts[0]
                        request.user.last_name = (
                            name_parts[1] if len(name_parts) > 1 else ""
                        )
                        request.user.save(
                            update_fields=["first_name", "last_name"]
                        )

                        profile.alternate_phone = alternate_phone
                        profile.gender = gender
                        profile.date_of_birth = date_of_birth
                        changed_fields.extend([
                            "alternate_phone", "gender", "date_of_birth"
                        ])
                        if new_identity_photo:
                            profile.identity_photo = new_identity_photo["url"]
                            profile.identity_photo_public_id = (
                                new_identity_photo["public_id"]
                            )
                            changed_fields.extend([
                                "identity_photo", "identity_photo_public_id"
                            ])
                        profile.save(update_fields=changed_fields)
                except Exception:
                    errors.append(
                        "Your personal information could not be saved. "
                        "Please try again."
                    )

        # ----------------------------------------------------
        # 2. PARENT / GUARDIAN INFORMATION
        # ----------------------------------------------------
        elif section == "guardian":
            fields = [
                ("guardian_full_name", "Guardian full name", 150, True),
                ("guardian_relationship", "Relationship", 50, True),
                ("guardian_phone", "Guardian phone number", 20, True),
                ("guardian_alternate_phone", "Guardian alternate phone", 20, False),
                ("guardian_email", "Guardian email address", 254, True),
            ]
            values = {}
            for field_name, label, limit, required in fields:
                value, error = _my_profile_clean_text(
                    request.POST, field_name, label, limit, required
                )
                values[field_name] = value
                if error:
                    errors.append(error)

            if values.get("guardian_phone"):
                error = _my_profile_valid_indian_phone(
                    values["guardian_phone"], "Guardian phone number", True
                )
                if error:
                    errors.append(error)
            if values.get("guardian_alternate_phone"):
                error = _my_profile_valid_indian_phone(
                    values["guardian_alternate_phone"],
                    "Guardian alternate phone",
                )
                if error:
                    errors.append(error)

            if values.get("guardian_email"):
                try:
                    validate_email(values["guardian_email"])
                except ValidationError:
                    errors.append("Enter a valid guardian email address.")

            if not errors:
                try:
                    for field_name, value in values.items():
                        setattr(profile, field_name, value)
                        changed_fields.append(field_name)
                    profile.save(update_fields=changed_fields)
                except Exception:
                    errors.append(
                        "Guardian information could not be saved. Please try again."
                    )

        # ----------------------------------------------------
        # 3. STUDY / WORK DETAILS
        # ----------------------------------------------------
        elif section == "study_work":
            status = request.POST.get("study_work_status", "").strip().lower()
            valid_statuses = {
                choice[0] for choice in StudentProfile.StudyWorkStatus.choices
            }
            if status not in valid_statuses:
                errors.append("Please select your current study/work status.")

            study_fields = [
                ("institution_or_workplace", "Institution or workplace", 200),
                ("education_qualification", "Qualification", 150),
                ("course_or_field", "Course or field of study", 150),
            ]
            values = {"study_work_status": status}
            for field_name, label, limit in study_fields:
                value, error = _my_profile_clean_text(
                    request.POST, field_name, label, limit
                )
                values[field_name] = value
                if error:
                    errors.append(error)

            if not errors:
                try:
                    for field_name, value in values.items():
                        setattr(profile, field_name, value)
                        changed_fields.append(field_name)
                    profile.save(update_fields=changed_fields)
                except Exception:
                    errors.append(
                        "Study/work details could not be saved. Please try again."
                    )

        # ----------------------------------------------------
        # 4. POSTAL ADDRESS
        # ----------------------------------------------------
        elif section == "address":
            address_fields = [
                ("address_house_street", "House / street", 255),
                ("address_locality", "Locality", 150),
                ("address_city", "City", 100),
                ("address_district", "District", 100),
                ("address_state", "State", 100),
                ("address_pin_code", "PIN code", 12),
                ("address_country", "Country", 100),
            ]
            values = {}
            for field_name, label, limit in address_fields:
                value, error = _my_profile_clean_text(
                    request.POST, field_name, label, limit, required=True
                )
                values[field_name] = value
                if error:
                    errors.append(error)

            pin_code = values.get("address_pin_code", "")
            country = values.get("address_country", "").casefold()
            if pin_code:
                if country in {"india", "भारत"}:
                    if not re.fullmatch(r"\d{6}", pin_code):
                        errors.append("Enter a valid 6-digit Indian PIN code.")
                elif not re.fullmatch(r"[A-Za-z0-9 -]{3,12}", pin_code):
                    errors.append("Enter a valid postal code.")

            if not errors:
                try:
                    for field_name, value in values.items():
                        setattr(profile, field_name, value)
                        changed_fields.append(field_name)
                    profile.save(update_fields=changed_fields)
                except Exception:
                    errors.append(
                        "Postal address could not be saved. Please try again."
                    )

        # ----------------------------------------------------
        # 5. OPTIONAL LEARNING INTERESTS
        # ----------------------------------------------------
        elif section == "learning":
            goals, error = _my_profile_clean_text(
                request.POST, "learning_goals", "Learning goals", 3000
            )
            if error:
                errors.append(error)

            raw_interests = request.POST.getlist("interested_exams_courses")
            if not raw_interests:
                raw_text = request.POST.get(
                    "interested_exams_courses_text", ""
                )
                raw_interests = raw_text.split(",") if raw_text else []

            interests = [
                " ".join(value.split())
                for value in raw_interests
                if value and value.strip()
            ]
            interests = list(dict.fromkeys(interests))
            if len(interests) > 20:
                errors.append("You can add up to 20 learning interests.")
            if any(len(value) > 100 for value in interests):
                errors.append(
                    "Each learning interest must be 100 characters or fewer."
                )

            if not errors:
                try:
                    profile.learning_goals = goals
                    profile.interested_exams_courses = interests
                    profile.save(update_fields=[
                        "learning_goals", "interested_exams_courses"
                    ])
                except Exception:
                    errors.append(
                        "Learning interests could not be saved. Please try again."
                    )

        # ----------------------------------------------------
        # ERROR HANDLING
        # ----------------------------------------------------
        if errors:
            # Restore in-memory instances if a database save raised after
            # assigning values, so the rerender shows persisted data only.
            profile.refresh_from_db()
            request.user.refresh_from_db()
            if new_identity_photo:
                try:
                    cloudinary.uploader.destroy(new_identity_photo["public_id"])
                except Exception:
                    pass
            for error in errors:
                messages.error(request, error)
            return render(
                request,
                "students/profile/my_profile.html",
                page_context(reopen_section=section, form_data=form_data),
                status=400,
            )

        # Refresh persisted values before calculating first completion.
        profile.refresh_from_db()
        request.user.refresh_from_db()

        if not profile.profile_completed and _my_profile_is_complete(
            profile, request.user
        ):
            profile.profile_completed = True
            profile.profile_completed_at = timezone.now()
            profile.save(update_fields=[
                "profile_completed", "profile_completed_at"
            ])
            messages.success(
                request,
                "Your profile is complete. You can now access your learning area.",
            )
        else:
            messages.success(
                request,
                "Your profile section has been saved successfully.",
            )

        # Remove the old identity image only after the replacement is saved.
        if new_identity_photo and old_identity_public_id:
            if old_identity_public_id != new_identity_photo["public_id"]:
                try:
                    cloudinary.uploader.destroy(old_identity_public_id)
                except Exception:
                    pass

        return redirect("student_my_profile")

    return render(
        request,
        "students/profile/my_profile.html",
        page_context(),
    )
    

# ============================================================
# LEARNING PROGRESS - SHARED ACCESS AND CALCULATION HELPERS
# ============================================================

def _learning_progress_profile_check(request):
    """
    Apply the same profile-completion and student-role restrictions
    used by My Learning.
    """
    profile_response = _student_learning_profile_gate(
        request,
        json_response=False,
    )

    if profile_response is not None:
        return profile_response

    if not is_student_user(request.user):
        messages.error(
            request,
            "Please use the student login area to access learning progress.",
        )
        return redirect("signin")

    return None


def _get_student_progress_purchase(request, batch_id):
    """
    Return only this student's active, unblocked purchase for this batch.
    A block applies to this batch only.
    """
    blocked_batch_ids = BatchStudentAccess.objects.filter(
        student=request.user,
        is_blocked=True,
    ).values_list("batch_id", flat=True)

    return get_object_or_404(
        StudentBatchPurchase.objects.select_related("batch").filter(
            student=request.user,
            batch_id=batch_id,
            status=StudentBatchPurchase.Status.ACTIVE,
        ).exclude(
            batch_id__in=blocked_batch_ids,
        )
    )


def _get_chapter_progress_data(student, chapter):
    """
    Adapter for templates that need the content objects as well as progress.
    The service returns only published, required content, by design.
    """
    progress = get_chapter_progress(student, chapter)

    videos = [row["content"] for row in progress["videos"]]
    pdfs = [row["content"] for row in progress["pdfs"]]
    quizzes = [row["content"] for row in progress["quizzes"]]

    return {
        "videos": videos,
        "pdfs": pdfs,
        "quizzes": quizzes,
        "progress": progress,
    }


def _get_published_batch_subjects(batch):
    return Subject.objects.filter(
        batch=batch,
        subject_status="published",
    ).order_by("pk")


def _get_published_subject_chapters(batch, subject):
    return CourseChapter.objects.filter(
        batch=batch,
        subject=subject,
        status="published",
    ).order_by("chapter_order", "pk")


# ============================================================
# LEARNING PROGRESS - MAIN DASHBOARD
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def learning_progress_view(request):
    profile_response = _learning_progress_profile_check(request)
    if profile_response is not None:
        return profile_response

    data = get_student_overall_progress(request.user)
    purchases = data["purchases"]

    return render(
        request,
        "students/learning_progress/dashboard.html",
        {
            "batch_rows": data["batch_rows"],
            "purchased_batches": purchases,
            "batch_count": data["batch_count"],

            "overall_progress": data["progress_percentage"],
            "overall_required_total": data["required_total"],
            "overall_completed_total": data["completed_total"],
            "overall_remaining_total": data["remaining_total"],

            # These totals come from ALL published content (required + optional).
            # The legacy context names are retained so existing templates continue
            # to work without a redesign.
            "total_required_videos": data["video_count"],
            "total_completed_videos": data["completed_video_count"],
            "total_required_pdfs": data["pdf_count"],
            "total_completed_pdfs": data["completed_pdf_count"],
            "total_required_quizzes": data["quiz_count"],
            "total_completed_quizzes": data["completed_quiz_count"],

            # Clear aliases for the actual meaning of the dashboard totals.
            "total_published_videos": data["video_count"],
            "total_watched_videos": data["completed_video_count"],
            "total_published_pdfs": data["pdf_count"],
            "total_studied_pdfs": data["completed_pdf_count"],
            "total_published_quizzes": data["quiz_count"],
            # Distinct quizzes attempted: multiple attempts on one quiz count once.
            "total_attempted_quizzes": data["attempted_quiz_count"],
            "total_passed_quizzes": data["completed_quiz_count"],

            "quiz_attempt_count": data["quiz_attempt_count"],
            "passed_quiz_attempt_count": data["passed_quiz_attempt_count"],
            "failed_quiz_attempt_count": data["failed_quiz_attempt_count"],

            "has_required_content": data["has_required_content"],
        },
    )


# ============================================================
# LEARNING PROGRESS - BATCH SUBJECTS
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def learning_progress_batch_view(request, batch_id):
    profile_response = _learning_progress_profile_check(request)
    if profile_response is not None:
        return profile_response

    purchase = _get_student_progress_purchase(request, batch_id)
    batch = purchase.batch

    # Required published content determines the batch completion percentage.
    progress = get_batch_progress(request.user, batch)

    # Activity totals include all published content, required and optional.
    activity = _get_published_batch_activity_counts(request.user, batch)

    return render(
        request,
        "students/learning_progress/batch_progress.html",
        {
            "batch": batch,
            "purchase": purchase,

            "subject_rows": progress["subject_rows"],
            "subject_count": progress["subject_count"],

            "required_total": progress["required_total"],
            "completed_total": progress["completed_total"],
            "remaining_total": progress["remaining_total"],
            "progress_percentage": progress["progress_percentage"],
            "has_required_content": progress["has_required_content"],

            "total_published_videos": activity["video_count"],
            "completed_videos": activity["completed_video_count"],
            "total_published_pdfs": activity["pdf_count"],
            "completed_pdfs": activity["completed_pdf_count"],
            "total_published_quizzes": activity["quiz_count"],
        },
    )


# ============================================================
# LEARNING PROGRESS - SUBJECT CHAPTERS
# ============================================================

@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def learning_progress_subject_view(request, batch_id, subject_id):
    profile_response = _learning_progress_profile_check(request)
    if profile_response is not None:
        return profile_response

    purchase = _get_student_progress_purchase(request, batch_id)
    batch = purchase.batch

    subject = get_object_or_404(
        Subject,
        pk=subject_id,
        batch=batch,
        subject_status="published",
    )

    data = get_subject_progress(request.user, batch, subject)

    # Subject summary cards count ALL published content (required + optional).
    # Subject completion percentage still uses required published content only.
    activity = _get_published_subject_activity_counts(
        request.user,
        batch,
        subject,
    )

    return render(
        request,
        "students/learning_progress/subject_progress.html",
        {
            "batch": batch,
            "subject": subject,
            "chapter_rows": data["chapter_rows"],
            "chapter_count": data["chapter_count"],
            "required_total": data["required_total"],
            "completed_total": data["completed_total"],
            "remaining_total": data["remaining_total"],
            "progress_percentage": data["progress_percentage"],
            "has_required_content": data["has_required_content"],

            "total_published_videos": activity["video_count"],
            "completed_videos": activity["completed_video_count"],
            "total_published_pdfs": activity["pdf_count"],
            "completed_pdfs": activity["completed_pdf_count"],
            "total_published_quizzes": activity["quiz_count"],
            "completed_quizzes": activity["completed_quiz_count"],
        },
    )


# ============================================================
# LEARNING PROGRESS - CHAPTER DETAILS
# ============================================================




@login_required(login_url="signin")
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def learning_progress_chapter_view(
    request,
    batch_id,
    subject_id,
    chapter_id,
):
    """
    Chapter Learning Progress.

    Preserves existing video and PDF progress.

    Supplies student-specific, submitted quiz attempt history
    and saved answer snapshots for the two quiz review popups.

    Only attempts belonging to the current student and current
    quiz content version are included in current progress history.
    """

    # ---------------------------------------------------------
    # STUDENT ACCESS AND PURCHASE VALIDATION
    # ---------------------------------------------------------

    profile_response = _learning_progress_profile_check(request)

    if profile_response is not None:
        return profile_response

    purchase = _get_student_progress_purchase(
        request,
        batch_id,
    )

    batch = purchase.batch

    subject = get_object_or_404(
        Subject,
        pk=subject_id,
        batch=batch,
        subject_status="published",
    )

    chapter = get_object_or_404(
        CourseChapter,
        pk=chapter_id,
        batch=batch,
        subject=subject,
        status="published",
    )

    # ---------------------------------------------------------
    # EXISTING CHAPTER PROGRESS
    # ---------------------------------------------------------

    progress = get_chapter_progress(
        request.user,
        chapter,
    )

    # Preserve existing video rows.
    video_rows = [
        {
            "content": row["content"],
            "is_required": True,
            "is_completed": row["is_completed"],
            "progress": row,
        }
        for row in progress["videos"]
    ]

    # Preserve existing PDF rows.
    pdf_rows = [
        {
            "content": row["content"],
            "is_required": True,
            "is_completed": row["is_completed"],
            "progress": row,
        }
        for row in progress["pdfs"]
    ]

    # ---------------------------------------------------------
    # QUIZ ATTEMPT HISTORY
    # ---------------------------------------------------------

    quiz_rows = []

    quiz_progress_rows = progress["quizzes"]

    quiz_objects = [
        row["content"]
        for row in quiz_progress_rows
    ]

    quiz_ids = [
        quiz.pk
        for quiz in quiz_objects
    ]

    current_quiz_versions = {
        quiz.pk: quiz.content_version
        for quiz in quiz_objects
    }

    attempts_by_quiz = {
        quiz_id: []
        for quiz_id in quiz_ids
    }

    # ---------------------------------------------------------
    # LOAD THIS STUDENT'S SUBMITTED ATTEMPTS
    # ---------------------------------------------------------

    if quiz_ids:

        attempt_queryset = (
            QuizAttempt.objects
            .filter(
                student=request.user,
                quiz_id__in=quiz_ids,
                status=QuizAttempt.Status.SUBMITTED,
            )
            .prefetch_related(
                Prefetch(
                    "answers",
                    queryset=(
                        QuizAttemptAnswer.objects
                        .order_by("pk")
                    ),
                    to_attr="review_answers",
                )
            )
            .order_by(
                "-submitted_at",
                "-pk",
            )
        )

        for attempt in attempt_queryset:

            # -------------------------------------------------
            # CURRENT QUIZ VERSION VALIDATION
            # -------------------------------------------------

            current_version = current_quiz_versions.get(
                attempt.quiz_id
            )

            if (
                attempt.quiz_content_version_snapshot
                != current_version
            ):
                continue

            # -------------------------------------------------
            # SCORE AND PASS RESULT
            # -------------------------------------------------

            percentage = calculate_quiz_attempt_percentage(
                attempt
            )

            is_passed = quiz_attempt_is_passed(
                attempt
            )

            answers = getattr(
                attempt,
                "review_answers",
                [],
            )

            # -------------------------------------------------
            # QUESTION REVIEW COUNTS
            # -------------------------------------------------

            correct_count = sum(
                1
                for answer in answers
                if answer.is_correct
            )

            wrong_count = sum(
                1
                for answer in answers
                if (
                    answer.selected_option_label
                    and not answer.is_correct
                )
            )

            unanswered_count = sum(
                1
                for answer in answers
                if not answer.selected_option_label
            )

            total_questions = len(answers)

            # -------------------------------------------------
            # ATTEMPT DURATION
            # -------------------------------------------------

            time_taken_seconds = None

            if (
                attempt.started_at
                and attempt.submitted_at
            ):
                duration = (
                    attempt.submitted_at
                    - attempt.started_at
                )

                time_taken_seconds = max(
                    int(duration.total_seconds()),
                    0,
                )

            # -------------------------------------------------
            # COMPLETE ATTEMPT DATA
            # -------------------------------------------------

            attempt_data = {
                # Original database record.
                "attempt": attempt,
                "attempt_id": attempt.pk,
                "attempt_number": attempt.attempt_number,

                # Result.
                "status": attempt.status,
                "is_passed": is_passed,

                # Score.
                "score": attempt.score,
                "maximum_marks": attempt.maximum_marks,
                "percentage": float(percentage),

                # Dates.
                "started_at": attempt.started_at,
                "submitted_at": attempt.submitted_at,

                # Duration.
                "time_taken_seconds": time_taken_seconds,

                # Question counts.
                "total_questions": total_questions,
                "correct_count": correct_count,
                "wrong_count": wrong_count,
                "unanswered_count": unanswered_count,

                # Saved historical answer records.
                # Never replace these with current quiz questions.
                "answers": answers,

                # Attempt configuration snapshots.
                "quiz_title_snapshot": (
                    attempt.quiz_title_snapshot
                ),
                "quiz_content_version_snapshot": (
                    attempt.quiz_content_version_snapshot
                ),
                "answering_time_minutes_snapshot": (
                    attempt.answering_time_minutes_snapshot
                ),
                "maximum_attempts_snapshot": (
                    attempt.maximum_attempts_snapshot
                ),
                "marks_per_question_snapshot": (
                    attempt.marks_per_question_snapshot
                ),

                # Pass requirement.
                "pass_percentage_required": (
                    float(QUIZ_PASS_PERCENTAGE)
                ),

                # Existing result URL.
                "result_url": reverse(
                    "student_quiz_result",
                    kwargs={
                        "attempt_id": attempt.pk,
                    },
                ),
            }

            attempts_by_quiz.setdefault(
                attempt.quiz_id,
                [],
            ).append(attempt_data)

    # ---------------------------------------------------------
    # BUILD QUIZ ROWS AND HISTORY SUMMARY
    # ---------------------------------------------------------

    for row in quiz_progress_rows:

        quiz = row["content"]

        attempts = attempts_by_quiz.get(
            quiz.pk,
            [],
        )

        # Attempts are already ordered newest first.
        total_attempts = len(attempts)

        passed_attempts = [
            item
            for item in attempts
            if item["is_passed"]
        ]

        failed_attempts = [
            item
            for item in attempts
            if not item["is_passed"]
        ]

        # Highest percentage.
        # If scores tie, the latest attempt remains selected
        # because the list is already ordered newest first.
        best_attempt = max(
            attempts,
            key=lambda item: item["percentage"],
            default=None,
        )

        latest_attempt = (
            attempts[0]
            if attempts
            else None
        )

        first_attempt = (
            attempts[-1]
            if attempts
            else None
        )

        # -----------------------------------------------------
        # QUIZ SUMMARY ROW
        # -----------------------------------------------------

        quiz_rows.append(
            {
                "content": quiz,

                "is_required": True,
                "is_completed": row["is_completed"],
                "progress": row,

                # Complete submitted attempt history.
                "attempts": attempts,

                # Individual attempt references.
                "first_attempt": first_attempt,
                "latest_attempt": latest_attempt,
                "best_attempt": best_attempt,

                # History summary counts.
                "total_attempts": total_attempts,
                "passed_attempts": len(passed_attempts),
                "failed_attempts": len(failed_attempts),

                # Best result.
                "best_score": (
                    best_attempt["score"]
                    if best_attempt
                    else 0
                ),

                "best_maximum_marks": (
                    best_attempt["maximum_marks"]
                    if best_attempt
                    else 0
                ),

                "best_percentage": (
                    best_attempt["percentage"]
                    if best_attempt
                    else 0
                ),

                # Latest result.
                "latest_score": (
                    latest_attempt["score"]
                    if latest_attempt
                    else 0
                ),

                "latest_percentage": (
                    latest_attempt["percentage"]
                    if latest_attempt
                    else 0
                ),

                # Attempt dates for the history popup.
                "first_attempt_at": (
                    first_attempt["started_at"]
                    if first_attempt
                    else None
                ),

                "latest_attempt_at": (
                    latest_attempt["submitted_at"]
                    if latest_attempt
                    else None
                ),

                # Pass requirement.
                "pass_percentage_required": (
                    float(QUIZ_PASS_PERCENTAGE)
                ),

                # Display condition.
                "has_attempts": bool(attempts),
            }
        )

    # ---------------------------------------------------------
    # RENDER EXISTING CHAPTER PROGRESS PAGE
    # ---------------------------------------------------------

    return render(
        request,
        "students/learning_progress/chapter_progress.html",
        {
            "batch": batch,
            "purchase": purchase,
            "subject": subject,
            "chapter": chapter,

            # Existing video and PDF rows.
            "video_rows": video_rows,
            "pdf_rows": pdf_rows,

            # Quiz history and popup data.
            "quiz_rows": quiz_rows,

            # Original content collections.
            "videos": [
                row["content"]
                for row in progress["videos"]
            ],

            "pdfs": [
                row["content"]
                for row in progress["pdfs"]
            ],

            "quizzes": [
                row["content"]
                for row in progress["quizzes"]
            ],

            # Existing chapter progress.
            "required_total": progress["required_total"],
            "completed_total": progress["completed_total"],
            "remaining_total": progress["remaining_total"],
            "progress_percentage": progress["progress_percentage"],
            "has_required_content": progress["has_required_content"],

            # Existing activity counts.
            "completed_video_count": (
                progress["completed_video_count"]
            ),

            "completed_pdf_count": (
                progress["completed_pdf_count"]
            ),

            "completed_quiz_count": (
                progress["completed_quiz_count"]
            ),

            # Existing completion rules.
            "quiz_pass_percentage": (
                float(QUIZ_PASS_PERCENTAGE)
            ),

            "video_completion_percentage": (
                float(VIDEO_COMPLETION_PERCENTAGE)
            ),

            # Existing navigation.
            "continue_learning_url": reverse(
                "my_learning_chapter",
                kwargs={
                    "batch_id": batch.pk,
                    "subject_id": subject.pk,
                    "chapter_id": chapter.pk,
                },
            ),
        },
    )


# ============================================================
# STUDENT VIDEO / PDF PROGRESS TRACKING ENDPOINTS
# ============================================================

def _tracking_json_error(message, status=400, **extra):
    payload = {
        "success": False,
        "message": message,
    }
    payload.update(extra)
    return JsonResponse(payload, status=status)


def _tracking_request_payload(request):
    """
    Accept either a JSON body or normal form-encoded POST data.
    """
    content_type = (request.content_type or "").lower()

    if "application/json" in content_type:
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

        return payload if isinstance(payload, dict) else None

    return request.POST


def _get_tracking_student_chapter(request, chapter_id):
    """
    Reuse the same profile gate, student-role rule and active/unblocked
    batch-purchase rule used by the Learning Progress pages.
    """
    if not is_student_user(request.user):
        return None, _tracking_json_error(
            "Student access required.",
            status=403,
        )

    profile_response = _student_learning_profile_gate(
        request,
        json_response=True,
    )
    if profile_response is not None:
        return None, profile_response

    chapter = get_object_or_404(
        CourseChapter.objects.select_related("batch", "subject"),
        pk=chapter_id,
        status="published",
        subject__subject_status="published",
    )

    purchase = _get_student_progress_purchase(
        request,
        chapter.batch_id,
    )

    return (purchase, chapter), None


def _normalise_video_intervals(raw_intervals, duration_seconds):
    """
    Validate short playback intervals before they are added to the
    student's unique watched coverage.

    The browser should submit small intervals (normally 5 seconds) only
    while the video is genuinely playing, visible and not seeking.
    """
    if not isinstance(raw_intervals, list) or not raw_intervals:
        return None

    if len(raw_intervals) > 30:
        return None

    cleaned = []

    for item in raw_intervals:
        if not isinstance(item, dict):
            return None

        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError, OverflowError):
            return None

        if start < 0 or end <= start:
            return None

        # A single browser report must represent only a short interval.
        if end - start > 10.5:
            return None

        if end > duration_seconds + 1:
            return None

        start = max(0.0, min(start, float(duration_seconds)))
        end = max(0.0, min(end, float(duration_seconds)))

        if end <= start:
            return None

        cleaned.append({
            "start": round(start, 2),
            "end": round(end, 2),
        })

    return cleaned


@login_required(login_url="signin")
@require_POST
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def track_video_progress_view(request, video_id):
    """
    Save actual playback intervals for one published video belonging to
    a batch the current student actively owns and is not blocked from.

    The endpoint does not trust a posted completion flag or percentage.
    Completion is recalculated from unique watched intervals server-side.
    """
    if not is_student_user(request.user):
        return _tracking_json_error(
            "Student access required.",
            status=403,
        )

    payload = _tracking_request_payload(request)
    if payload is None:
        return _tracking_json_error("Invalid tracking payload.")

    video = get_object_or_404(
        ChapterVideo.objects.select_related(
            "chapter",
            "chapter__batch",
            "chapter__subject",
        ),
        pk=video_id,
        status="published",
        chapter__status="published",
        chapter__subject__subject_status="published",
    )

    purchase_result, gate_response = _get_tracking_student_chapter(
        request,
        video.chapter_id,
    )
    if gate_response is not None:
        return gate_response

    # The chapter lookup above and the purchase check bind the content to
    # the student's own active, unblocked batch purchase.
    try:
        reported_duration = int(payload.get("duration_seconds"))
    except (TypeError, ValueError, OverflowError):
        return _tracking_json_error("A valid video duration is required.")

    if reported_duration <= 0 or reported_duration > 86400:
        return _tracking_json_error("The video duration is invalid.")

    intervals = _normalise_video_intervals(
        payload.get("intervals"),
        reported_duration,
    )
    if intervals is None:
        return _tracking_json_error("Invalid playback intervals.")

    try:
        last_position = int(payload.get("last_position_seconds", 0))
    except (TypeError, ValueError, OverflowError):
        last_position = 0

    last_position = max(0, min(last_position, reported_duration))

    now = timezone.now()
    current_version = max(int(video.content_version or 1), 1)

    with transaction.atomic():
        progress, created = StudentVideoProgress.objects.select_for_update().get_or_create(
            student=request.user,
            video=video,
            content_version=current_version,
            defaults={
                "video_name_snapshot": video.video_name,
                "chapter_id_snapshot": video.chapter_id,
                "chapter_name_snapshot": video.chapter.chapter_name,
                "duration_seconds": reported_duration,
                "last_position_seconds": last_position,
                "watched_intervals": intervals,
                "first_watched_at": now,
                "last_watched_at": now,
            },
        )

        if not created:
            if progress.duration_seconds <= 0:
                progress.duration_seconds = reported_duration
            elif abs(progress.duration_seconds - reported_duration) > 2:
                return _tracking_json_error(
                    "The video duration changed. Reload the lesson and try again.",
                    status=409,
                )

            existing = (
                progress.watched_intervals
                if isinstance(progress.watched_intervals, list)
                else []
            )
            progress.watched_intervals = existing + intervals
            progress.video_name_snapshot = video.video_name
            progress.chapter_id_snapshot = video.chapter_id
            progress.chapter_name_snapshot = video.chapter.chapter_name
            progress.last_position_seconds = last_position
            progress.last_watched_at = now
            if not progress.first_watched_at:
                progress.first_watched_at = now

        calculated = calculate_video_progress(progress)
        progress.watched_seconds = calculated["watched_seconds"]
        progress.progress_percentage = Decimal(
            str(calculated["progress_percentage"])
        )
        progress.status = calculated["status"]

        if calculated["is_completed"]:
            if not progress.completed_at:
                progress.completed_at = now
        else:
            progress.completed_at = None

        progress.save()

    return JsonResponse({
        "success": True,
        "video_id": video.pk,
        "content_version": current_version,
        "watched_seconds": calculated["watched_seconds"],
        "duration_seconds": progress.duration_seconds,
        "progress_percentage": calculated["progress_percentage"],
        "is_completed": calculated["is_completed"],
        "status": calculated["status"],
    })


@login_required(login_url="signin")
@require_POST
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def track_pdf_progress_view(request, pdf_id):
    """
    Mark the current PDF version completed when the student clicks its
    thumbnail preview link to open the PDF in a new browser tab.

    PDF page counts, page visibility, and reading duration are not used.
    Selecting a PDF card or downloading the file does not complete it.
    """
    if not is_student_user(request.user):
        return _tracking_json_error(
            "Student access required.",
            status=403,
        )

    pdf = get_object_or_404(
        ChapterPDF.objects.select_related(
            "chapter",
            "chapter__batch",
            "chapter__subject",
        ),
        pk=pdf_id,
        status="published",
        chapter__status="published",
        chapter__subject__subject_status="published",
    )

    # Keep the same purchase, batch-access, and profile-completion gates
    # used by the existing learning progress endpoints.
    purchase_result, gate_response = _get_tracking_student_chapter(
        request,
        pdf.chapter_id,
    )
    if gate_response is not None:
        return gate_response

    if not pdf.pdf_file:
        return _tracking_json_error(
            "This PDF is currently unavailable.",
            status=404,
        )

    now = timezone.now()
    current_version = max(int(pdf.content_version or 1), 1)

    with transaction.atomic():
        progress, created = (
            StudentPDFProgress.objects.select_for_update().get_or_create(
                student=request.user,
                pdf=pdf,
                content_version=current_version,
                defaults={
                    "pdf_name_snapshot": pdf.pdf_name,
                    "chapter_id_snapshot": pdf.chapter_id,
                    "chapter_name_snapshot": pdf.chapter.chapter_name,
                    "total_pages": 0,
                    "viewed_pages": [],
                    "last_viewed_page": 0,
                    "progress_percentage": Decimal("100.00"),
                    "status": StudentPDFProgress.Status.COMPLETED,
                    "first_opened_at": now,
                    "last_opened_at": now,
                    "completed_at": now,
                },
            )
        )

        if not created:
            progress.pdf_name_snapshot = pdf.pdf_name
            progress.chapter_id_snapshot = pdf.chapter_id
            progress.chapter_name_snapshot = pdf.chapter.chapter_name

            if not progress.first_opened_at:
                progress.first_opened_at = now

            progress.last_opened_at = now
            progress.progress_percentage = Decimal("100.00")
            progress.status = StudentPDFProgress.Status.COMPLETED

            if not progress.completed_at:
                progress.completed_at = now

            progress.save(update_fields=[
                "pdf_name_snapshot",
                "chapter_id_snapshot",
                "chapter_name_snapshot",
                "first_opened_at",
                "last_opened_at",
                "progress_percentage",
                "status",
                "completed_at",
                "updated_at",
            ])

    return JsonResponse({
        "success": True,
        "pdf_id": pdf.pk,
        "content_version": current_version,
        "progress_percentage": 100.0,
        "is_completed": True,
        "status": "completed",
        "message": "PDF open recorded and marked completed.",
    })