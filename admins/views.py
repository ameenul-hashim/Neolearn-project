from PIL import Image, UnidentifiedImageError
from django.core.files.uploadedfile import UploadedFile
from admins.models import CouponBatchRule
from admins.models import AdminProfile
from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.contrib.auth import authenticate,login,logout
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import cache_control
from django.contrib import messages
from courses.models import CourseChapter
import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from django.db.models import Sum
from django.db.models.functions import TruncDate
from admins.models import Batch, Subject
from teachers.models import Teacher, TeacherBatch, TeacherSubject
from orders.models import Order, OrderItem, Payment, Refund, OrderCoupon
from students.models import StudentProfile
import secrets
from django.db import IntegrityError, transaction
from django.views.decorators.http import require_POST
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db.models import Q, Count,Prefetch
from django.db.models.deletion import ProtectedError
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.contrib.auth.password_validation import validate_password
from orders.models import StudentBatchPurchase
from orders.helpers import (
    execute_refund,
    create_order_timeline_event,
)
from .decorators import admin_required
from .helpers import (
    create_batch,
    update_batch,
    build_batch_context,
    can_delete_batch,
    can_archive_batch,
    can_publish_batch,
    can_edit_batch,

    # Coupon helpers
    build_coupon_form_context,
    parse_and_validate_coupon,
    save_coupon_batch_rules,
    create_coupon_instance,
    update_coupon_instance,
    add_coupon_errors_to_messages,
    get_coupon_listing_context,
    toggle_coupon_status,
    can_delete_coupon,
    delete_coupon,

    # Order Management helpers
    get_admin_order_listing_context,
    get_admin_order_detail,
    save_admin_order_selection,
    remove_admin_order_selection,
    clear_admin_order_selections,

    # Refund Management helpers
    get_admin_refund_listing_context,
    get_admin_refund_detail,
    get_admin_refund_summary,
    get_admin_refund_type,
    get_admin_refund_item_count,
    get_admin_refund_amount,

)

from django.shortcuts import get_object_or_404
from django.core.mail import send_mail
from admins.models import (Batch,Subject,Coupon,FAQVideo,BatchChangeLog,BatchStudentAccess)
from django.db import models,transaction
from teachers.models import (Teacher,TeacherBatch,TeacherSubject,)
from decimal import Decimal
from django.http import JsonResponse
from django.utils import timezone

from .validators import (validate_create_batch, validate_create_batch_step, validate_edit_batch, validate_edit_batch_step,)
from cloudinary.uploader import destroy



@cache_control(no_cache=True,must_revalidate=True,no_store=True)
def admin_signin_view(request):

    # IF ALREADY LOGGED IN
    if request.user.is_authenticated:
        if (request.user.is_staff or request.user.is_superuser):
            return redirect('admin_dashboard')

    # POST METHOD

    if request.method == 'POST':
        email=request.POST.get('email')
        password=request.POST.get('password')

        # EMPTY FIELD CHECK
        if not email or not password:
            messages.error(request,'All fields are required.')
            return redirect('admin_signin')

        # EMAIL FORMAT CHECK
        try:
            validate_email(email)
        except ValidationError:
            messages.error(request,'Enter a valid email address.')
            return redirect('admin_signin')

        # USER EXIST CHECK
        try:
            existing_user=User.objects.get(email=email)
        except User.DoesNotExist:
            messages.error(request,'Admin account not found.')
            return redirect('admin_signin')

        # AUTHENTICATION
        user=authenticate(request,username=existing_user.username,password=password)

        # PASSWORD ERROR
        if user is None:
            messages.error(request,'Incorrect password.')
            return redirect('admin_signin')

        # STAFF / SUPERUSER CHECK
        if (not user.is_staff and  not user.is_superuser):
            messages.error(request,('Access denied. ''Admin login only.'))
            return redirect('admin_signin')

        # LOGIN
        login(request,user)
        messages.success(request,'Admin login successful.')
        return redirect('admin_dashboard')
    return render(request, "admins/admin_signin.html")


@cache_control(no_cache=True,must_revalidate=True,no_store=True)
@admin_required
def admin_dashboard_view(request):

    # BLOCK NORMAL USERS
    if (not request.user.is_staff and not request.user.is_superuser):
        messages.error(request,'Access denied.')
        return redirect('admin_signin')

    response = render(request, 'admins/dashboard/dashboard.html')

    response['Cache-Control']=('no-cache, no-store, must-revalidate')

    response['Pragma']='no-cache'

    response['Expires']='0'

    return response


@login_required(login_url='admin_signin')
def admin_logout_view(request):

    logout(request)

    request.session.flush()

    response = redirect('admin_signin')

    response.delete_cookie('sessionid')

    response.delete_cookie('csrftoken')

    messages.success(request,'Logged out successfully.')

    return response


# ==========================================================
# ADMIN SETTINGS
# ==========================================================

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def admin_settings_view(request):
    user = request.user

    # Only staff and superusers can access admin settings.
    if not (user.is_staff or user.is_superuser):
        messages.error(request, "Access denied. Admin access only.")
        return redirect("admin_signin")

    profile, _ = AdminProfile.objects.get_or_create(user=user)

    if request.method == "POST":
        action = request.POST.get("action", "").strip()

        # ----------------------------------------------
        # PROFILE: full name, bio and profile image
        # ----------------------------------------------
        if action == "profile":
            full_name = request.POST.get("full_name", "").strip()
            bio = request.POST.get("bio", "").strip()
            uploaded_image = request.FILES.get("profile_image")

            if not full_name:
                messages.error(request, "Full name is required.")

            elif len(full_name) > 100:
                messages.error(
                    request, "Full name cannot exceed 100 characters."
                )

            elif len(bio) > 250:
                messages.error(
                    request, "Bio cannot exceed 250 characters."
                )

            else:
                image_is_valid = True

                if uploaded_image:
                    if uploaded_image.size > 2 * 1024 * 1024:
                        messages.error(
                            request,
                            "Profile image must not exceed 2 MB."
                        )
                        image_is_valid = False

                    elif uploaded_image.name.rsplit(".", 1)[-1].lower() not in {
                        "jpg", "jpeg", "png"
                    }:
                        messages.error(
                            request,
                            "Only JPG, JPEG and PNG profile images are allowed."
                        )
                        image_is_valid = False

                    else:
                        try:
                            uploaded_image.seek(0)

                            with Image.open(uploaded_image) as image:
                                if image.format not in {"JPEG", "PNG"}:
                                    raise ValueError("Unsupported image format.")
                                image.verify()

                            uploaded_image.seek(0)

                        except (UnidentifiedImageError, OSError, ValueError):
                            messages.error(
                                request,
                                "The uploaded file is not a valid JPG or PNG image."
                            )
                            image_is_valid = False

                if image_is_valid:
                    profile.full_name = full_name
                    profile.bio = bio

                    if uploaded_image:
                        profile.profile_image = uploaded_image

                    profile.save()

                    messages.success(
                        request, "Profile details updated successfully."
                    )
                    return redirect("admin_settings")

        # ----------------------------------------------
        # ACCOUNT: username and email
        # ----------------------------------------------
        elif action == "account":
            username = request.POST.get("username", "").strip()
            email = request.POST.get("email", "").strip().lower()

            if not username:
                messages.error(request, "Username is required.")

            elif len(username) > 150:
                messages.error(
                    request, "Username cannot exceed 150 characters."
                )

            elif User.objects.filter(
                username__iexact=username
            ).exclude(pk=user.pk).exists():
                messages.error(
                    request,
                    "This username already exists. Please choose another."
                )

            elif not email:
                messages.error(request, "Email address is required.")

            else:
                try:
                    validate_email(email)
                except ValidationError:
                    messages.error(
                        request, "Please enter a valid email address."
                    )
                else:
                    if User.objects.filter(
                        email__iexact=email
                    ).exclude(pk=user.pk).exists():
                        messages.error(
                            request,
                            "This email address is already used by another account."
                        )
                    else:
                        try:
                            with transaction.atomic():
                                user.username = username
                                user.email = email
                                user.save(
                                    update_fields=["username", "email"]
                                )

                        except IntegrityError:
                            messages.error(
                                request,
                                "These account details conflict with an existing account."
                            )
                        else:
                            messages.success(
                                request,
                                "Username and email updated successfully."
                            )
                            return redirect("admin_settings")

        # ----------------------------------------------
        # SECURITY: change password
        # ----------------------------------------------
        elif action == "password":
            current_password = request.POST.get("current_password", "")
            new_password = request.POST.get("new_password", "")
            confirm_password = request.POST.get("confirm_password", "")

            if not current_password or not new_password or not confirm_password:
                messages.error(
                    request, "All password fields are required."
                )

            elif not user.check_password(current_password):
                messages.error(
                    request, "Your current password is incorrect."
                )

            elif len(new_password) < 8:
                messages.error(
                    request,
                    "New password must contain at least 8 characters."
                )

            elif not re.search(r"[A-Z]", new_password):
                messages.error(
                    request,
                    "New password must contain at least one uppercase letter."
                )

            elif not re.search(r"[a-z]", new_password):
                messages.error(
                    request,
                    "New password must contain at least one lowercase letter."
                )

            elif not re.search(r"\d", new_password):
                messages.error(
                    request,
                    "New password must contain at least one number."
                )

            elif not re.search(r"[^A-Za-z0-9]", new_password):
                messages.error(
                    request,
                    "New password must contain at least one special character."
                )

            elif new_password != confirm_password:
                messages.error(
                    request,
                    "New password and confirmation do not match."
                )

            else:
                try:
                    validate_password(new_password, user=user)
                except ValidationError as exc:
                    for error in exc.messages:
                        messages.error(request, error)
                else:
                    user.set_password(new_password)
                    user.save(update_fields=["password"])

                    # Keep the admin logged in after changing the password.
                    from django.contrib.auth import update_session_auth_hash
                    update_session_auth_hash(request, user)

                    messages.success(
                        request, "Password changed successfully."
                    )
                    return redirect("admin_settings")

        else:
            messages.error(
                request, "Invalid settings request. Please try again."
            )

    context = {
        "profile": profile,
        "admin_user": user,
    }

    response = render(
        request,
        "admins/settings/admin_settings.html",
        context,
    )

    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"

    return response

# ==========================================================
# ADMIN STUDENT LISTING
# ==========================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
def admin_students_view(request):
    """
    Admin student listing.

    Features:
    - Search by username, email, first name, last name,
      and NeoLearn Student ID.
    - Filter by account status.
    - Filter by purchased batch.
    - Sort students.
    - Paginate students.
    - Show active purchase count and purchase history.
    """

    if not request.user.is_staff and not request.user.is_superuser:
        messages.error(request, "Access denied.")
        return redirect("admin_signin")

    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "all")
    sort = request.GET.get("sort", "newest")
    selected_batch = request.GET.get("batch", "").strip()

    students = (
        User.objects
        .filter(
            is_staff=False,
            is_superuser=False,
            teacher_profile__isnull=True,
        )
        .select_related("studentprofile")
        .annotate(
            enrolled_courses=Count(
                "purchased_batches",
                filter=Q(purchased_batches__status="active"),
                distinct=True,
            )
        )
    )

    # ------------------------------------------------------
    # SEARCH
    # ------------------------------------------------------

    if search:
        students = students.filter(
            Q(username__icontains=search)
            | Q(email__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(studentprofile__neo_student_id__icontains=search)
        ).distinct()

    # ------------------------------------------------------
    # ACCOUNT STATUS FILTER
    # ------------------------------------------------------

    if status == "active":
        students = students.filter(is_active=True)

    elif status == "inactive":
        students = students.filter(is_active=False)

    # ------------------------------------------------------
    # PURCHASED BATCH FILTER
    # ------------------------------------------------------

    if selected_batch:
        if selected_batch.isdigit():
            students = students.filter(
                purchased_batches__batch_id=int(selected_batch)
            ).distinct()
        else:
            selected_batch = ""

    # ------------------------------------------------------
    # SORTING
    # ------------------------------------------------------

    if sort == "oldest":
        students = students.order_by("date_joined", "id")

    elif sort == "a-z":
        students = students.order_by("username", "id")

    elif sort == "z-a":
        students = students.order_by("-username", "id")

    else:
        sort = "newest"
        students = students.order_by("-date_joined", "-id")

    # ------------------------------------------------------
    # PAGINATION
    # ------------------------------------------------------

    paginator = Paginator(students, 10)
    page_obj = paginator.get_page(request.GET.get("page"))

    # ------------------------------------------------------
    # PREPARE STUDENT DETAILS AND PURCHASE HISTORY
    # FOR THE CURRENT PAGE ONLY
    # ------------------------------------------------------

    student_list = list(page_obj.object_list)
    student_ids = [student.id for student in student_list]

    purchases_by_student = {
        student_id: []
        for student_id in student_ids
    }

    if student_ids:
        purchases = (
            StudentBatchPurchase.objects
            .filter(student_id__in=student_ids)
            .select_related("batch", "order", "order_item")
            .order_by("-purchased_at", "-id")
        )

        for purchase in purchases:
            purchases_by_student[purchase.student_id].append(purchase)

    for student in student_list:
        profile = getattr(student, "studentprofile", None)

        student.neo_student_id_display = (
            profile.neo_student_id
            if profile
            else ""
        )

        student.batch_purchases_list = (
            purchases_by_student.get(student.id, [])
        )

    # ------------------------------------------------------
    # FILTER DROPDOWN DATA
    # ------------------------------------------------------

    batches = Batch.objects.order_by("batch_name")

    context = {
        "page_obj": page_obj,
        "students": student_list,
        "search": search,
        "status": status,
        "sort": sort,
        "batches": batches,
        "selected_batch": selected_batch,
    }

    return render(
        request,
        "admins/students/students.html",
        context,
    )


# ==========================================================
# EDIT STUDENT
# ==========================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
@require_POST
def edit_student_view(request, user_id):
    """
    Update a student's username and optionally their password.

    Email is intentionally read-only.
    An empty password field keeps the existing password.
    """

    student = get_object_or_404(
        User.objects.filter(
            is_staff=False,
            is_superuser=False,
            teacher_profile__isnull=True,
        ),
        id=user_id,
    )

    username = request.POST.get("username", "").strip()
    new_password = request.POST.get("new_password", "")

    # ------------------------------------------------------
    # USERNAME VALIDATION
    # ------------------------------------------------------

    if not username:
        messages.error(request, "Username is required.")
        return redirect("admin_students")

    if User.objects.filter(
        username__iexact=username
    ).exclude(
        id=student.id
    ).exists():
        messages.error(request, "That username is already in use.")
        return redirect("admin_students")

    # ------------------------------------------------------
    # PASSWORD VALIDATION
    # ------------------------------------------------------

    if new_password:
        try:
            validate_password(new_password, user=student)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect("admin_students")

    # ------------------------------------------------------
    # SAVE
    # ------------------------------------------------------

    student.username = username

    if new_password:
        student.set_password(new_password)

    student.save()

    messages.success(
        request,
        f"Student '{student.username}' updated successfully.",
    )

    return redirect("admin_students")


# ==========================================================
# BLOCK STUDENT
# ==========================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
@require_POST
def block_student_view(request, user_id):

    student = get_object_or_404(
        User.objects.filter(
            is_staff=False,
            is_superuser=False,
            teacher_profile__isnull=True,
        ),
        id=user_id,
    )

    student.is_active = False
    student.save(update_fields=["is_active"])

    messages.success(
        request,
        f"Student '{student.username}' blocked successfully.",
    )

    return redirect("admin_students")


# ==========================================================
# UNBLOCK STUDENT
# ==========================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
@require_POST
def unblock_student_view(request, user_id):

    student = get_object_or_404(
        User.objects.filter(
            is_staff=False,
            is_superuser=False,
            teacher_profile__isnull=True,
        ),
        id=user_id,
    )

    student.is_active = True
    student.save(update_fields=["is_active"])

    messages.success(
        request,
        f"Student '{student.username}' unblocked successfully.",
    )

    return redirect("admin_students")


# ==========================================================
# DELETE STUDENT
# ==========================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
@require_POST
def delete_student_view(request, user_id):

    student = get_object_or_404(
        User.objects.filter(
            is_staff=False,
            is_superuser=False,
            teacher_profile__isnull=True,
        ),
        id=user_id,
    )

    username = student.username

    try:
        student.delete()

    except ProtectedError:
        messages.error(
            request,
            (
                f"Student '{username}' has purchase or order "
                "records that protect this account from deletion. "
                "Keep the account and block it if access must stop."
            ),
        )
        return redirect("admin_students")

    messages.success(
        request,
        f"Student '{username}' deleted successfully.",
    )

    return redirect("admin_students")


# ==========================================================
# BATCH-WISE STUDENT MANAGEMENT
# ==========================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
def batch_student_management_view(request, batch_id):
    """
    Show only students with an active purchase for this batch.

    This view is read-only with respect to purchases and payments.
    BatchStudentAccess is used only to display the separate
    batch-specific access restriction.
    """

    batch = get_object_or_404(Batch, pk=batch_id)

    search = request.GET.get("search", "").strip()
    access_filter = request.GET.get("access", "all").strip().lower()
    sort = request.GET.get("sort", "newest").strip().lower()

    # Only successfully purchased and currently active enrollments.
    purchases = (
        StudentBatchPurchase.objects
        .filter(
            batch=batch,
            status=StudentBatchPurchase.Status.ACTIVE,
        )
        .select_related(
            "student",
            "order",
            "order_item",
        )
        .order_by("-purchased_at", "-id")
    )

    if search:
        purchases = purchases.filter(
            Q(student__username__icontains=search)
            | Q(student__email__icontains=search)
            | Q(student__first_name__icontains=search)
            | Q(student__last_name__icontains=search)
            | Q(
                student__studentprofile__neo_student_id__icontains=search
            )
        )

    # Get the blocked student IDs for this batch only.
    blocked_student_ids = set(
        BatchStudentAccess.objects.filter(
            batch=batch,
            is_blocked=True,
        ).values_list("student_id", flat=True)
    )

    # Access filter does not change purchase status.
    if access_filter == "blocked":
        purchases = purchases.filter(
            student_id__in=blocked_student_ids
        )
    elif access_filter == "allowed":
        purchases = purchases.exclude(
            student_id__in=blocked_student_ids
        )
    else:
        access_filter = "all"

    # Sorting.
    if sort == "oldest":
        purchases = purchases.order_by("purchased_at", "id")
    elif sort == "name_asc":
        purchases = purchases.order_by(
            "student__first_name",
            "student__last_name",
            "student__username",
        )
    elif sort == "name_desc":
        purchases = purchases.order_by(
            "-student__first_name",
            "-student__last_name",
            "-student__username",
        )
    else:
        sort = "newest"
        purchases = purchases.order_by("-purchased_at", "-id")

    # Summary counts are independent of the active filters.
    total_purchased = StudentBatchPurchase.objects.filter(
        batch=batch,
        status=StudentBatchPurchase.Status.ACTIVE,
    ).count()

    blocked_count = BatchStudentAccess.objects.filter(
        batch=batch,
        is_blocked=True,
        student__purchased_batches__batch=batch,
        student__purchased_batches__status=StudentBatchPurchase.Status.ACTIVE,
    ).values("student_id").distinct().count()

    allowed_count = max(total_purchased - blocked_count, 0)

    paginator = Paginator(purchases, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    # Add display-only access status to each purchase row.
    for purchase in page_obj.object_list:
        purchase.access_is_blocked = (
            purchase.student_id in blocked_student_ids
        )

        profile = getattr(
            purchase.student,
            "studentprofile",
            None,
        )

        purchase.neo_student_id_display = (
            getattr(profile, "neo_student_id", "")
            if profile else ""
        )

    context = {
        "batch": batch,
        "page_obj": page_obj,
        "purchases": page_obj.object_list,
        "search": search,
        "access_filter": access_filter,
        "sort": sort,
        "total_purchased": total_purchased,
        "blocked_count": blocked_count,
        "allowed_count": allowed_count,
    }

    return render(
        request,
        "admins/batches/batch_student_management.html",
        context,
    )

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def admin_batches_view(request):
    """
    Admin batch listing.

    Supplies the data required by admins/batches/batches.html:
    - status summary cards;
    - search, batch-wise, teacher-wise and status filters;
    - active teacher assignments for the teacher popup/avatar stack;
    - current offer-aware prices;
    - publish/admission date values used by the template.

    All marketplace statuses and display values are calculated for this
    response only. This view does not change or save Batch records.
    """
    now = timezone.now()

    search = request.GET.get("search", "").strip()
    selected_batch = request.GET.get("batch", "").strip()
    selected_teacher = request.GET.get("teacher", "").strip()
    selected_status = request.GET.get("status", "").strip().lower()

    # ------------------------------------------------------
    # BASE QUERYSET AND FILTER DROPDOWN OPTIONS
    # ------------------------------------------------------
    all_batches_qs = Batch.objects.all().order_by("-id")

    batch_filter_options = Batch.objects.only(
        "id", "batch_name"
    ).order_by("batch_name")

    teacher_filter_options = (
        Teacher.objects.filter(
            is_blocked=False,
            user__is_active=True,
        )
        .select_related("user")
        .order_by("full_name")
    )

    # The template currently prints teacher.name in the dropdown, while the
    # Teacher model fields used elsewhere in this project use full_name.
    # Add a display-only alias without changing the model.
    teacher_filter_options = list(teacher_filter_options)
    for teacher_option in teacher_filter_options:
        teacher_option.name = teacher_option.full_name

    # ------------------------------------------------------
    # SEARCH AND BATCH FILTERS
    # ------------------------------------------------------
    filtered_qs = all_batches_qs

    if search:
        filtered_qs = filtered_qs.filter(
            Q(batch_name__icontains=search)
            | Q(batch_description__icontains=search)
        )

    if selected_batch:
        if selected_batch.isdigit():
            filtered_qs = filtered_qs.filter(id=int(selected_batch))
        else:
            selected_batch = ""

    # ------------------------------------------------------
    # LOAD BATCH RECORDS AND CALCULATE MARKETPLACE STATUS
    # ------------------------------------------------------
    all_batch_records = list(all_batches_qs)
    status_by_batch_id = {}

    for batch in all_batch_records:
        batch_status = (getattr(batch, "batch_status", "") or "").lower()
        publish_type = (getattr(batch, "publish_type", "") or "").lower()
        publish_datetime = getattr(batch, "publish_datetime", None)
        admission_close_datetime = getattr(
            batch, "admission_close_datetime", None
        )

        if batch_status == "archived":
            marketplace_status = "archived"
        elif (
            batch_status == "published"
            and admission_close_datetime
            and admission_close_datetime <= now
        ):
            marketplace_status = "archived"
        elif (
            batch_status == "published"
            and publish_type == "scheduled"
            and publish_datetime
            and publish_datetime > now
        ):
            marketplace_status = "coming_soon"
        elif batch_status == "published":
            marketplace_status = "published"
        else:
            marketplace_status = "draft"

        status_by_batch_id[batch.id] = marketplace_status

    # ------------------------------------------------------
    # TEACHER-WISE FILTER
    # ------------------------------------------------------
    if selected_teacher:
        if selected_teacher.isdigit():
            teacher_batch_ids = (
                TeacherBatch.objects.filter(
                    teacher_id=int(selected_teacher),
                    is_active=True,
                    teacher__is_blocked=False,
                    teacher__user__is_active=True,
                )
                .values_list("batch_id", flat=True)
                .distinct()
            )
            filtered_qs = filtered_qs.filter(id__in=teacher_batch_ids)
        else:
            selected_teacher = ""

    # ------------------------------------------------------
    # STATUS FILTER
    # ------------------------------------------------------
    if selected_status in {"draft", "drafted"}:
        allowed_status_ids = [
            batch_id for batch_id, status_value in status_by_batch_id.items()
            if status_value == "draft"
        ]
        filtered_qs = filtered_qs.filter(id__in=allowed_status_ids)
    elif selected_status in {"coming_soon", "coming-soon"}:
        allowed_status_ids = [
            batch_id for batch_id, status_value in status_by_batch_id.items()
            if status_value == "coming_soon"
        ]
        filtered_qs = filtered_qs.filter(id__in=allowed_status_ids)
    elif selected_status == "published":
        allowed_status_ids = [
            batch_id for batch_id, status_value in status_by_batch_id.items()
            if status_value == "published"
        ]
        filtered_qs = filtered_qs.filter(id__in=allowed_status_ids)
    elif selected_status == "archived":
        allowed_status_ids = [
            batch_id for batch_id, status_value in status_by_batch_id.items()
            if status_value == "archived"
        ]
        filtered_qs = filtered_qs.filter(id__in=allowed_status_ids)
    else:
        selected_status = ""

    batches = list(filtered_qs)

    # ------------------------------------------------------
    # ACTIVE TEACHER ASSIGNMENTS FOR THE CARD AVATARS + POPUP
    # ------------------------------------------------------
    batch_ids = [batch.id for batch in batches]
    assignments_by_batch = {batch_id: [] for batch_id in batch_ids}

    if batch_ids:
        active_assignments = (
            TeacherBatch.objects.filter(
                batch_id__in=batch_ids,
                is_active=True,
                teacher__is_blocked=False,
                teacher__user__is_active=True,
            )
            .select_related("teacher", "teacher__user", "batch")
            .order_by("teacher__full_name", "id")
        )

        for assignment in active_assignments:
            assignments_by_batch.setdefault(
                assignment.batch_id, []
            ).append(assignment)

    # ------------------------------------------------------
    # ACTIVE STUDENT COUNTS (DISPLAY-ONLY DATA)
    # ------------------------------------------------------
    student_counts = {}
    if batch_ids:
        purchase_count_rows = (
            StudentBatchPurchase.objects.filter(
                batch_id__in=batch_ids,
                status=StudentBatchPurchase.Status.ACTIVE,
            )
            .values("batch_id")
            .annotate(total=Count("student_id", distinct=True))
        )
        student_counts = {
            row["batch_id"]: row["total"]
            for row in purchase_count_rows
        }

    # ------------------------------------------------------
    # CURRENT PRICE / OFFER VALUES AND PER-CARD DISPLAY DATA
    # ------------------------------------------------------
    for batch in batches:
        current_price = batch.get_current_price()
        original_price = batch.original_price

        batch.display_price = current_price
        batch.has_current_discount = (
            original_price is not None
            and current_price is not None
            and current_price < original_price
        )

        if batch.has_current_discount:
            batch.display_discount_amount = original_price - current_price
        else:
            batch.display_discount_amount = Decimal("0.00")

        batch.active_teacher_assignments = assignments_by_batch.get(
            batch.id, []
        )
        batch.student_count = student_counts.get(batch.id, 0)
        # Display-only status alias. Do not assign to batch.marketplace_status:
        # that name is a read-only @property defined on the Batch model.
        batch.admin_marketplace_status = status_by_batch_id.get(
            batch.id, "draft"
        )
        # Use the model's actual publication timestamp for admin display.
        batch.display_published_at = getattr(batch, "published_at", None)

    # ------------------------------------------------------
    # SUMMARY COUNTS — ALWAYS BASED ON ALL BATCHES, NOT FILTERED
    # ------------------------------------------------------
    total_batches_count = len(all_batch_records)
    draft_batches_count = sum(
        1 for value in status_by_batch_id.values() if value == "draft"
    )
    coming_soon_batches_count = sum(
        1 for value in status_by_batch_id.values()
        if value == "coming_soon"
    )
    published_batches_count = sum(
        1 for value in status_by_batch_id.values()
        if value == "published"
    )
    archived_batches_count = sum(
        1 for value in status_by_batch_id.values()
        if value == "archived"
    )
    active_batches_count = published_batches_count

    context = {
        "batches": batches,
        "now": now,
        "total_batches_count": total_batches_count,
        "active_batches_count": active_batches_count,
        "draft_batches_count": draft_batches_count,
        "coming_soon_batches_count": coming_soon_batches_count,
        "published_batches_count": published_batches_count,
        "archived_batches_count": archived_batches_count,
        "batch_filter_options": batch_filter_options,
        "teacher_filter_options": teacher_filter_options,
        "selected_batch": selected_batch,
        "selected_teacher": selected_teacher,
        "selected_status": selected_status,
        "search": search,
    }

    return render(
        request,
        "admins/batches/batches.html",
        context,
    )


@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def create_batch_view(request):

    context = build_batch_context()

    if request.method == "POST":

        # Intermediate Next clicks validate only the requested section.
        # They never create a Batch or persist uploaded files as model records.
        if request.POST.get("action") == "validate_step":
            try:
                validate_create_batch_step(
                    request, request.POST.get("current_step")
                )
                return JsonResponse({"success": True})
            except ValidationError as exc:
                return JsonResponse(
                    {"success": False, "errors": {"__all__": exc.messages}},
                    status=400,
                )
            except Exception:
                import traceback
                traceback.print_exc()
                return JsonResponse(
                    {"success": False, "message": "Unable to validate this section. Please try again."},
                    status=500,
                )

        # Step 7 Save Batch: validate the complete form and save once.
        # The Create Batch page submits this final request through AJAX. This
        # keeps the existing browser form (including selected upload files)
        # alive when server-side validation fails, instead of reloading Step 1.
        is_ajax_submit = (
            request.headers.get("x-requested-with") == "XMLHttpRequest"
        )

        try:
            cleaned_data = validate_create_batch(request)
            create_batch(cleaned_data,changed_by=request.user)

            messages.success(request, "Batch created successfully.")

            if is_ajax_submit:
                return JsonResponse({
                    "success": True,
                    "redirect_url": redirect("admin_batches").url,
                })

            return redirect("admin_batches")

        except ValidationError as exc:
            error_messages = exc.messages or [
                "Please correct the batch details and try again."
            ]

            if is_ajax_submit:
                return JsonResponse(
                    {
                        "success": False,
                        "errors": {"__all__": error_messages},
                    },
                    status=400,
                )

            messages.error(request, error_messages[0])
            context["form_data"] = request.POST
            context["active_step"] = 7
            context["restore_form"] = True
            return render(
                request,
                "admins/batches/create_batch.html",
                context,
            )

        except Exception as exc:
            import traceback
            traceback.print_exc()

            error_message = str(exc) or (
                "Unable to save this batch. Please try again."
            )

            if is_ajax_submit:
                return JsonResponse(
                    {
                        "success": False,
                        "message": error_message,
                    },
                    status=500,
                )

            messages.error(request, error_message)
            context["form_data"] = request.POST
            context["active_step"] = 7
            context["restore_form"] = True
            return render(
                request,
                "admins/batches/create_batch.html",
                context,
            )

    context["form_data"] = {}
    return render(
        request,
        "admins/batches/create_batch.html",
        context,
    )

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def edit_batch_view(request, batch_id):

    batch = get_object_or_404(Batch, id=batch_id)

    # Count every historical purchase record for this batch.
    # Refunded or revoked purchases still count as a past purchase, so a batch
    # with purchase history cannot be moved back to Draft.
    student_count = StudentBatchPurchase.objects.filter(
        batch_id=batch.id
    ).count()

    context = build_batch_context(
        batch=batch,
        extra_context={
            "student_count": student_count,
            "editable_fields": can_edit_batch(batch, student_count),
        },
    )

    if request.method == "POST":

        # Intermediate Next clicks validate only the requested Edit Batch step.
        # They do not call update_batch() and do not save any Batch/model data.
        if request.POST.get("action") == "validate_step":
            try:
                validate_edit_batch_step(
                    request=request,
                    batch=batch,
                    step=request.POST.get("current_step"),
                    student_count=student_count,
                )
                return JsonResponse({"success": True})
            except ValidationError as exc:
                return JsonResponse(
                    {
                        "success": False,
                        "errors": {"__all__": exc.messages or [str(exc)]},
                    },
                    status=400,
                )
            except Exception:
                import traceback
                traceback.print_exc()
                return JsonResponse(
                    {
                        "success": False,
                        "message": "Unable to validate this section. Please try again.",
                    },
                    status=500,
                )

        is_ajax_submit = (
            request.headers.get("x-requested-with") == "XMLHttpRequest"
        )

        try:
            # Final Step 7 submission always runs the complete existing Edit
            # Batch validation again before the existing update helper is used.
            cleaned_data = validate_edit_batch(
                request=request,
                batch=batch,
                student_count=student_count,
            )

            update_batch(
                batch=batch,
                cleaned_data=cleaned_data,
                changed_by=request.user,
            )

            messages.success(request, "Batch updated successfully.")

            if is_ajax_submit:
                return JsonResponse({
                    "success": True,
                    "redirect_url": redirect("admin_batches").url,
                })

            return redirect("admin_batches")

        except ValidationError as exc:
            error_messages = exc.messages or [
                "Please correct the batch details and try again."
            ]

            if is_ajax_submit:
                return JsonResponse(
                    {
                        "success": False,
                        "errors": {"__all__": error_messages},
                    },
                    status=400,
                )

            messages.error(request, error_messages[0])
            context["form_data"] = request.POST
            context["active_step"] = 7
            context["restore_form"] = True
            return render(
                request,
                "admins/batches/edit_batch.html",
                context,
            )

        except Exception as exc:
            import traceback
            traceback.print_exc()
            error_message = str(exc) or (
                "Unable to update this batch. Please try again."
            )

            if is_ajax_submit:
                return JsonResponse(
                    {"success": False, "message": error_message},
                    status=500,
                )

            messages.error(request, error_message)
            context["form_data"] = request.POST
            context["active_step"] = 7
            context["restore_form"] = True
            return render(
                request,
                "admins/batches/edit_batch.html",
                context,
            )

    context["form_data"] = batch
    return render(
        request,
        "admins/batches/edit_batch.html",
        context,
    )

# ==========================================================
# BATCH TIMELINE
# ==========================================================


# ==========================================================
# BATCH TIMELINE
# ==========================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
def batch_timeline_view(request, batch_id):

    batch = get_object_or_404(
        Batch,
        pk=batch_id,
    )

    logs_queryset = (
        BatchChangeLog.objects
        .filter(batch=batch)
        .select_related("changed_by")
        .order_by("-changed_at", "-pk")
    )

    # ------------------------------------------------------
    # GROUP FIELD LOGS INTO TIMELINE EVENTS
    # One event_id represents one create/edit save operation.
    # ------------------------------------------------------

    grouped_events = {}

    for log in logs_queryset:

        # Older or manually created records without an event_id
        # must remain separate events.
        event_key = (
            log.event_id
            if log.event_id is not None
            else f"legacy-{log.pk}"
        )

        if event_key not in grouped_events:
            grouped_events[event_key] = {
                "event_id": log.event_id,
                "action": log.action,
                "changed_at": log.changed_at,
                "changed_by": log.changed_by,
                "fields": [],
            }

        event = grouped_events[event_key]

        # Keep the latest timestamp for the grouped event.
        if log.changed_at > event["changed_at"]:
            event["changed_at"] = log.changed_at

        # --------------------------------------------------
        # READABLE FIELD LABELS AND CHOICE VALUES
        # --------------------------------------------------

        try:
            model_field = Batch._meta.get_field(
                log.field_name
            )

            log.display_field_name = (
                model_field.verbose_name.title()
            )

            if model_field.choices:
                choices = dict(model_field.flatchoices)

                log.old_value = choices.get(
                    log.old_value,
                    log.old_value,
                )

                log.new_value = choices.get(
                    log.new_value,
                    log.new_value,
                )

        except Exception:
            log.display_field_name = (
                log.field_name.replace("_", " ").title()
            )

        event["fields"].append(log)

    # ------------------------------------------------------
    # SORT EVENTS: NEWEST FIRST
    # ------------------------------------------------------

    events = sorted(
        grouped_events.values(),
        key=lambda event: event["changed_at"],
        reverse=True,
    )

    # ------------------------------------------------------
    # PAGINATION
    # 30 complete events per page, not individual fields.
    # ------------------------------------------------------

    paginator = Paginator(events, 30)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    # ------------------------------------------------------
    # TEMPLATE CONTEXT
    # ------------------------------------------------------

    context = {
        "batch": batch,
        "page_obj": page_obj,
        "events": page_obj.object_list,
        "total_events": paginator.count,
    }

    return render(
        request,
        "admins/batches/batch_timeline.html",
        context,
    )


def batch_subjects(request, batch_id):
    """Display a batch's subjects, assigned teachers and linked coupons."""

    batch = get_object_or_404(Batch, id=batch_id)
    now = timezone.now()

    # Keep the existing subject search and batch-wide statistics.
    subject_queryset = Subject.objects.filter(
        batch=batch
    ).order_by("subject_name")

    total_subject_count = subject_queryset.count()
    published_subject_count = subject_queryset.filter(
        subject_status="published"
    ).count()

    search = request.GET.get("search", "").strip()
    if search:
        subject_queryset = subject_queryset.filter(
            subject_name__icontains=search
        )

    subjects = list(subject_queryset)
    subject_ids = [subject.id for subject in subjects]

    # Keep the existing active-teacher filtering and de-duplication.
    active_assignments = (
        TeacherSubject.objects.filter(
            subject_id__in=subject_ids,
            batch=batch,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        )
        .select_related("teacher", "subject")
        .order_by("teacher__full_name")
    )

    active_teacher_ids = {
        assignment.teacher_id
        for assignment in active_assignments
    }

    active_batch_teacher_ids = set(
        TeacherBatch.objects.filter(
            batch=batch,
            teacher_id__in=active_teacher_ids,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        ).values_list("teacher_id", flat=True)
    )

    teachers_by_subject = {}
    for assignment in active_assignments:
        if assignment.teacher_id not in active_batch_teacher_ids:
            continue
        subject_teachers = teachers_by_subject.setdefault(
            assignment.subject_id, {}
        )
        subject_teachers[assignment.teacher_id] = assignment.teacher

    for subject in subjects:
        assigned_teachers = list(
            teachers_by_subject.get(subject.id, {}).values()
        )
        subject.card_teachers = assigned_teachers
        subject.card_teacher_count = len(assigned_teachers)

    batch_teacher_count = (
        TeacherBatch.objects.filter(
            batch=batch,
            is_active=True,
            teacher__is_blocked=False,
            teacher__user__is_active=True,
        )
        .values("teacher_id")
        .distinct()
        .count()
    )

    # Coupons are connected to batches through CouponBatchRule.
    # Include enabled and disabled rules in the total so the popup can
    # explain each linked coupon's actual state.
    coupon_rules = (
        CouponBatchRule.objects.filter(batch=batch)
        .select_related("coupon")
        .order_by("-created_at")
    )

    batch_coupon_items = []
    coupon_active_count = 0
    coupon_upcoming_count = 0
    coupon_expired_count = 0

    for rule in coupon_rules:
        coupon = rule.coupon
        usage_limit_reached = (
            coupon.usage_limit is not None
            and coupon.used_count >= coupon.usage_limit
        )

        if not rule.is_enabled or coupon.status != "active" or not coupon.is_active:
            status_key = "inactive"
            status_label = "Inactive"
        elif coupon.valid_until and now > coupon.valid_until:
            status_key = "expired"
            status_label = "Expired"
            coupon_expired_count += 1
        elif coupon.valid_from and now < coupon.valid_from:
            status_key = "upcoming"
            status_label = "Upcoming"
            coupon_upcoming_count += 1
        elif usage_limit_reached:
            status_key = "inactive"
            status_label = "Limit reached"
        else:
            status_key = "active"
            status_label = "Active"
            coupon_active_count += 1

        if coupon.discount_type == "percentage":
            discount_label = f"{coupon.discount_value:g}% OFF"
        else:
            discount_label = f"₹{coupon.discount_value:,.0f} OFF"

        batch_coupon_items.append({
            "coupon": coupon,
            "status_key": status_key,
            "status_label": status_label,
            "discount_label": discount_label,
        })

    context = {
        "batch": batch,
        "subjects": subjects,
        "search": search,
        "total_subject_count": total_subject_count,
        "published_subject_count": published_subject_count,
        "batch_teacher_count": batch_teacher_count,
        "batch_coupon_items": batch_coupon_items,
        "coupon_total_count": len(batch_coupon_items),
        "coupon_active_count": coupon_active_count,
        "coupon_upcoming_count": coupon_upcoming_count,
        "coupon_expired_count": coupon_expired_count,
    }

    return render(
        request,
        "admins/subjects/batch_subjects.html",
        context,
    )



@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def delete_batch_view(request, batch_id):

    batch = get_object_or_404(Batch, id=batch_id)

    if request.method == "POST":

        confirm_name = request.POST.get("confirm_name", "").strip()

        # =====================================================
        # Empty Validation
        # =====================================================

        if not confirm_name:

            messages.error(
                request,
                "Please enter the batch name to confirm deletion."
            )

            return render(
                request,
                "admins/batches/delete_batch.html",
                {
                    "batch": batch,
                },
            )

        # =====================================================
        # Batch Name Validation
        # =====================================================

        if confirm_name != batch.batch_name:

            messages.error(
                request,
                "Batch name does not match."
            )

            return render(
                request,
                "admins/batches/delete_batch.html",
                {
                    "batch": batch,
                },
            )

        # =====================================================
        # Archived Batch Validation
        # Preserve the existing rule: archived batches cannot
        # be permanently deleted through this view.
        # =====================================================

        if batch.batch_status == "archived":

            messages.error(
                request,
                "Archived batches cannot be deleted."
            )

            return redirect("admin_batches")

        # =====================================================
        # SUBJECT PROTECTION
        # A batch containing even one subject cannot be deleted.
        # =====================================================

        if Subject.objects.filter(batch_id=batch.pk).exists():

            messages.error(
                request,
                "This batch has subjects. Remove or transfer its subjects "
                "before deleting the batch."
            )

            return redirect("admin_batches")

        # =====================================================
        # STUDENT PURCHASE / ACTIVE LEARNING PROTECTION
        # Protect all purchase history, including active, revoked
        # and refunded purchases. This preserves order history too.
        # =====================================================

        if StudentBatchPurchase.objects.filter(batch_id=batch.pk).exists():

            messages.error(
                request,
                "Students have purchased this batch. It cannot be "
                "permanently deleted."
            )

            return redirect("admin_batches")

        # Save the Cloudinary public ID before deleting the database row.
        # Cloudinary cleanup happens only after the database deletion
        # succeeds, so the batch never loses its image before a blocked
        # database deletion.
        thumbnail_public_id = None

        if batch.batch_thumbnail:
            thumbnail_public_id = getattr(
                batch.batch_thumbnail,
                "public_id",
                None,
            )

        # =====================================================
        # FINAL CHECKS + DATABASE DELETE
        # Recheck related records while the batch row is locked.
        # =====================================================

        try:

            with transaction.atomic():

                batch = Batch.objects.select_for_update().get(
                    pk=batch.pk
                )

                # Recheck the archived rule in case the batch status
                # changed after the initial page validation.
                if batch.batch_status == "archived":

                    messages.error(
                        request,
                        "Archived batches cannot be deleted."
                    )

                    return redirect("admin_batches")

                # Final subject check inside the transaction.
                if Subject.objects.filter(batch_id=batch.pk).exists():

                    messages.error(
                        request,
                        "This batch has subjects. Remove or transfer its "
                        "subjects before deleting the batch."
                    )

                    return redirect("admin_batches")

                # Final purchase-history check inside the transaction.
                if StudentBatchPurchase.objects.filter(
                    batch_id=batch.pk
                ).exists():

                    messages.error(
                        request,
                        "Students have purchased this batch. It cannot be "
                        "permanently deleted."
                    )

                    return redirect("admin_batches")

                batch.delete()

        except (ProtectedError, IntegrityError):
            messages.error(
                request,
                "This batch has related student, purchase, or protected "
                "records and cannot be deleted."
            )

            return redirect("admin_batches")

        # =====================================================
        # CLOUDINARY CLEANUP
        # Run only after the database deletion has succeeded.
        # A Cloudinary failure must not undo or misreport the
        # successful database deletion.
        # =====================================================

        if thumbnail_public_id:

            try:
                destroy(thumbnail_public_id)

            except Exception:
                logging.exception(
                    "Unable to delete Cloudinary thumbnail for batch %s",
                    batch_id,
                )

        messages.success(
            request,
            "Batch deleted successfully."
        )

        return redirect("admin_batches")

    return render(
        request,
        "admins/batches/delete_batch.html",
        {
            "batch": batch,
        },
    )


@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def admin_subjects_view(request):
    """
    Admin subject listing.

    Existing search and batch filtering are preserved.
    Additional filters:
    - Subject status: all / published / draft
    - Teacher assignment: all / assigned / not_assigned

    A subject is considered assigned only when it has at least one
    valid active TeacherSubject assignment AND the teacher has active
    access to that same batch through TeacherBatch.
    """

    # ======================================================
    # SEARCH AND FILTER VALUES
    # ======================================================

    search = request.GET.get("search", "").strip()
    selected_batch = request.GET.get("batch", "").strip()
    status_filter = request.GET.get("status", "all").strip().lower()
    teacher_assignment_filter = request.GET.get(
        "teacher_assignment", "all"
    ).strip().lower()

    # Accept only the supported filter values.
    if status_filter not in {"all", "published", "draft"}:
        status_filter = "all"

    if teacher_assignment_filter not in {
        "all", "assigned", "not_assigned"
    }:
        teacher_assignment_filter = "all"

    batches = Batch.objects.order_by("batch_name")
    selected_batch_obj = None

    # Validate the selected batch.
    if selected_batch:
        if selected_batch.isdigit():
            selected_batch_obj = batches.filter(
                id=int(selected_batch)
            ).first()

        if selected_batch_obj is None:
            selected_batch = ""

    # ======================================================
    # BASE SUBJECT QUERYSET
    # ======================================================

    subjects = Subject.objects.select_related(
        "batch"
    ).order_by(
        "batch__batch_name",
        "subject_name",
    )

    # Existing subject-name search.
    if search:
        subjects = subjects.filter(
            subject_name__icontains=search
        )

    # Existing batch filter.
    if selected_batch_obj:
        subjects = subjects.filter(
            batch=selected_batch_obj
        )

    # Existing Draft / Published status field.
    if status_filter in {"published", "draft"}:
        subjects = subjects.filter(
            subject_status=status_filter
        )

    # Convert to a list so valid teacher details can be attached.
    subject_list = list(subjects)
    subject_ids = [subject.id for subject in subject_list]

    # ======================================================
    # VALID ACTIVE TEACHER ASSIGNMENTS
    # ======================================================

    active_subject_assignments = TeacherSubject.objects.filter(
        subject_id__in=subject_ids,
        is_active=True,
        teacher__is_blocked=False,
        teacher__user__is_active=True,
    ).select_related(
        "teacher",
        "batch",
    ).order_by(
        "teacher__full_name"
    )

    # Find active batch assignments for these teachers.
    teacher_ids = {
        assignment.teacher_id
        for assignment in active_subject_assignments
    }
    batch_ids = {
        assignment.batch_id
        for assignment in active_subject_assignments
    }

    active_batch_pairs = set(
        TeacherBatch.objects.filter(
            teacher_id__in=teacher_ids,
            batch_id__in=batch_ids,
            is_active=True,
        ).values_list(
            "teacher_id",
            "batch_id",
        )
    )

    # Group only valid teachers by subject.
    teachers_by_subject = {}

    for assignment in active_subject_assignments:
        assignment_pair = (
            assignment.teacher_id,
            assignment.batch_id,
        )

        # Teacher must have both active subject and batch access.
        if assignment_pair not in active_batch_pairs:
            continue

        teachers_by_subject.setdefault(
            assignment.subject_id,
            []
        ).append(assignment.teacher)

    # Attach teacher information and the valid teacher count.
    for subject in subject_list:
        card_teachers = teachers_by_subject.get(
            subject.id,
            []
        )

        subject.card_teachers = card_teachers
        subject.card_teacher_count = len(card_teachers)

    # ======================================================
    # TEACHER ASSIGNMENT FILTER
    # Apply this AFTER valid assignment counts are calculated.
    # ======================================================

    if teacher_assignment_filter == "assigned":
        subject_list = [
            subject for subject in subject_list
            if subject.card_teacher_count > 0
        ]

    elif teacher_assignment_filter == "not_assigned":
        subject_list = [
            subject for subject in subject_list
            if subject.card_teacher_count == 0
        ]

    # ======================================================
    # SUBJECT STATISTICS
    # Keep these global, exactly as before; filters do not
    # change the dashboard statistic cards.
    # ======================================================

    total_subject_count = Subject.objects.count()

    published_subject_count = Subject.objects.filter(
        subject_status="published"
    ).count()

    draft_subject_count = Subject.objects.filter(
        subject_status="draft"
    ).count()

    # ======================================================
    # TOTAL ASSIGNED TEACHERS
    # Preserve the existing global unique-teacher count.
    # ======================================================

    all_active_assignments = TeacherSubject.objects.filter(
        is_active=True,
        teacher__is_blocked=False,
        teacher__user__is_active=True,
    ).values_list(
        "teacher_id",
        "batch_id",
    ).distinct()

    all_assignment_pairs = list(all_active_assignments)

    all_teacher_ids = {
        teacher_id
        for teacher_id, batch_id in all_assignment_pairs
    }
    all_batch_ids = {
        batch_id
        for teacher_id, batch_id in all_assignment_pairs
    }

    all_active_batch_pairs = set(
        TeacherBatch.objects.filter(
            teacher_id__in=all_teacher_ids,
            batch_id__in=all_batch_ids,
            is_active=True,
        ).values_list(
            "teacher_id",
            "batch_id",
        )
    )

    assigned_teacher_total = len({
        teacher_id
        for teacher_id, batch_id in all_assignment_pairs
        if (teacher_id, batch_id) in all_active_batch_pairs
    })

    # ======================================================
    # FILTERED RESULT COUNT AND CONTEXT
    # ======================================================

    subject_count = len(subject_list)

    context = {
        "subjects": subject_list,
        "batches": batches,

        "search": search,
        "selected_batch": selected_batch,
        "selected_batch_obj": selected_batch_obj,

        "status_filter": status_filter,
        "teacher_assignment_filter": teacher_assignment_filter,

        "subject_count": subject_count,

        "total_subject_count": total_subject_count,
        "published_subject_count": published_subject_count,
        "draft_subject_count": draft_subject_count,
        "assigned_teacher_total": assigned_teacher_total,
    }

    return render(
        request,
        "admins/subjects/subjects.html",
        context,
    )

# ==========================================================
# CREATE SUBJECT
# ==========================================================

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def create_subject_view(request):
    """
    Create a subject from the main Subjects page or a specific
    Batch > Subjects page.

    A valid return_batch_id returns the admin to the same batch
    after successful creation. All validation is performed server-side.
    """
    from django.db import IntegrityError, transaction
    from PIL import Image, UnidentifiedImageError

    template_name = "admins/subjects/create_subject.html"
    batches = Batch.objects.order_by("batch_name")
    allowed_extensions = {"jpg", "jpeg", "png", "webp"}
    extension_to_format = {
        "jpg": "JPEG",
        "jpeg": "JPEG",
        "png": "PNG",
        "webp": "WEBP",
    }
    maximum_file_size = 5 * 1024 * 1024

    if request.method == "GET":
        requested_batch_id = request.GET.get("batch", "").strip()
        requested_return_batch_id = request.GET.get(
            "return_batch_id", ""
        ).strip()

        selected_batch_id = ""
        return_batch_id = ""

        if requested_batch_id:
            try:
                selected_batch = batches.get(pk=requested_batch_id)
            except (Batch.DoesNotExist, ValueError, TypeError):
                messages.error(request, "Selected batch does not exist.")
                return redirect("admin_subjects")

            selected_batch_id = str(selected_batch.pk)

            if requested_return_batch_id == selected_batch_id:
                return_batch_id = selected_batch_id

        context = {
            "batches": batches,
            "selected_batch_id": selected_batch_id,
            "return_batch_id": return_batch_id,
            "form_data": {},
        }
        return render(request, template_name, context)

    if request.method != "POST":
        return redirect("admin_subjects")

    batch_id = request.POST.get("batch", "").strip()
    posted_return_batch_id = request.POST.get(
        "return_batch_id", ""
    ).strip()
    subject_name = request.POST.get("subject_name", "").strip()
    subject_description = request.POST.get(
        "subject_description", ""
    ).strip()
    subject_status = request.POST.get("subject_status", "").strip()
    subject_thumbnail = request.FILES.get("subject_thumbnail")

    context = {
        "batches": batches,
        "selected_batch_id": batch_id,
        "return_batch_id": "",
        "form_data": request.POST,
    }

    def show_form_error(error_message, valid_batch_id=""):
        messages.error(request, error_message)
        context["selected_batch_id"] = valid_batch_id or batch_id
        return render(request, template_name, context)

    # Batch validation
    if not batch_id:
        return show_form_error("Please select a batch.")

    try:
        batch = batches.get(pk=batch_id)
    except (Batch.DoesNotExist, ValueError, TypeError):
        return show_form_error("Selected batch does not exist.")

    return_batch_id = (
        str(batch.pk)
        if posted_return_batch_id == str(batch.pk)
        else ""
    )
    context["return_batch_id"] = return_batch_id

    # Subject name validation
    if not subject_name:
        return show_form_error(
            "Subject name is required.", str(batch.pk)
        )

    name_max_length = Subject._meta.get_field("subject_name").max_length
    if name_max_length and len(subject_name) > name_max_length:
        return show_form_error(
            f"Subject name cannot exceed {name_max_length} characters.",
            str(batch.pk),
        )

    if Subject.objects.filter(
        batch=batch, subject_name__iexact=subject_name
    ).exists():
        return show_form_error(
            "This subject already exists in the selected batch.",
            str(batch.pk),
        )

    # Description validation
    if not subject_description.strip():
        return show_form_error(
            "Subject description is required.", str(batch.pk)
        )

    description_max_length = Subject._meta.get_field(
        "subject_description"
    ).max_length
    if (
        description_max_length
        and len(subject_description) > description_max_length
    ):
        return show_form_error(
            f"Subject description cannot exceed {description_max_length} characters.",
            str(batch.pk),
        )

    # Status validation
    if subject_status not in {"draft", "published"}:
        return show_form_error(
            "Please select a valid publishing status.", str(batch.pk)
        )

    # Thumbnail is required when creating a subject
    if not subject_thumbnail:
        return show_form_error(
            "Subject thumbnail is required.", str(batch.pk)
        )

    extension = (
        subject_thumbnail.name.rsplit(".", 1)[-1].lower()
        if "." in subject_thumbnail.name
        else ""
    )

    if extension not in allowed_extensions:
        return show_form_error(
            "Only JPG, JPEG, PNG and WEBP images are allowed.",
            str(batch.pk),
        )

    if subject_thumbnail.size > maximum_file_size:
        return show_form_error(
            "Subject thumbnail must not exceed 5 MB.",
            str(batch.pk),
        )

    # Verify the actual file content and ensure its content matches
    # the filename extension (e.g. a PNG cannot be renamed to .jpg).
    try:
        subject_thumbnail.seek(0)
        with Image.open(subject_thumbnail) as uploaded_image:
            actual_format = uploaded_image.format
            expected_format = extension_to_format[extension]

            if actual_format != expected_format:
                raise ValueError("Image extension and content do not match.")

            uploaded_image.verify()

        subject_thumbnail.seek(0)
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ):
        try:
            subject_thumbnail.seek(0)
        except (AttributeError, OSError):
            pass

        return show_form_error(
            "Please upload a valid image. The selected file must match its "
            "JPG, JPEG, PNG or WEBP extension.",
            str(batch.pk),
        )

    subject_thumbnail.seek(0)

    # Save safely and handle a duplicate submitted at the same time
    try:
        with transaction.atomic():
            Subject.objects.create(
                batch=batch,
                subject_name=subject_name,
                subject_description=subject_description,
                subject_thumbnail=subject_thumbnail,
                subject_status=subject_status,
            )
    except IntegrityError:
        return show_form_error(
            "This subject already exists in the selected batch.",
            str(batch.pk),
        )

    messages.success(request, "Subject created successfully.")

    if return_batch_id == str(batch.pk):
        return redirect("batch_subjects", batch_id=batch.pk)

    return redirect("admin_subjects")



# ==========================================================
# EDIT SUBJECT
# ==========================================================

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def edit_subject_view(request, subject_id):
    """
    Update a subject.

    - Retains the existing thumbnail when no replacement is uploaded.
    - Validates all subject fields on the backend.
    - Returns to the originating batch's Subjects page when
      Edit was opened from a batch.
    - Returns to the main Subjects listing otherwise.
    """

    from django.db import IntegrityError, transaction
    from PIL import Image, UnidentifiedImageError

    subject = get_object_or_404(Subject, id=subject_id)

    # Remember the batch from which this Edit page was opened.
    original_batch_id = subject.batch_id

    batches = Batch.objects.order_by("batch_name")
    template_name = "admins/subjects/edit_subject.html"

    # ------------------------------------------------------
    # RETURN LOCATION
    # ------------------------------------------------------

    requested_return_batch_id = (
        request.POST.get(
            "return_batch_id",
            request.GET.get("return_batch_id", "")
        ) or ""
    ).strip()

    return_to_batch = (
        requested_return_batch_id == str(original_batch_id)
    )

    return_batch_id = (
        original_batch_id if return_to_batch else ""
    )

    allowed_extensions = {"jpg", "jpeg", "png", "webp"}

    extension_to_format = {
        "jpg": "JPEG",
        "jpeg": "JPEG",
        "png": "PNG",
        "webp": "WEBP",
    }

    maximum_file_size = 5 * 1024 * 1024

    # ------------------------------------------------------
    # INITIAL PAGE LOAD
    # ------------------------------------------------------

    if request.method != "POST":
        return render(
            request,
            template_name,
            {
                "subject": subject,
                "batches": batches,
                "return_to_batch": return_to_batch,
                "return_batch_id": return_batch_id,
            },
        )

    # ------------------------------------------------------
    # POST DATA
    # ------------------------------------------------------

    batch_id = request.POST.get("batch", "").strip()

    subject_name = request.POST.get(
        "subject_name", ""
    ).strip()

    subject_description = request.POST.get(
        "subject_description", ""
    ).strip()

    subject_status = request.POST.get(
        "subject_status", ""
    ).strip()

    new_thumbnail = request.FILES.get("subject_thumbnail")

    context = {
        "subject": subject,
        "batches": batches,
        "form_data": request.POST,
        "selected_batch_id": batch_id,
        "return_to_batch": return_to_batch,
        "return_batch_id": return_batch_id,
    }

    def show_edit_error(error_message):
        messages.error(request, error_message)

        return render(
            request,
            template_name,
            context,
        )

    # ------------------------------------------------------
    # BATCH VALIDATION
    # ------------------------------------------------------

    if not batch_id:
        return show_edit_error(
            "Please select a batch."
        )

    try:
        batch = batches.get(pk=batch_id)

    except (Batch.DoesNotExist, ValueError, TypeError):
        return show_edit_error(
            "Selected batch does not exist."
        )

    # ------------------------------------------------------
    # SUBJECT NAME VALIDATION
    # ------------------------------------------------------

    if not subject_name:
        return show_edit_error(
            "Subject name is required."
        )

    name_max_length = Subject._meta.get_field(
        "subject_name"
    ).max_length

    if (
        name_max_length
        and len(subject_name) > name_max_length
    ):
        return show_edit_error(
            f"Subject name cannot exceed "
            f"{name_max_length} characters."
        )

    duplicate_exists = Subject.objects.filter(
        batch=batch,
        subject_name__iexact=subject_name,
    ).exclude(
        pk=subject.pk
    ).exists()

    if duplicate_exists:
        return show_edit_error(
            "A subject with this name already exists "
            "in the selected batch."
        )

    # ------------------------------------------------------
    # SUBJECT DESCRIPTION VALIDATION
    # ------------------------------------------------------

    if not subject_description:
        return show_edit_error(
            "Subject description is required."
        )

    description_max_length = Subject._meta.get_field(
        "subject_description"
    ).max_length

    if (
        description_max_length
        and len(subject_description) > description_max_length
    ):
        return show_edit_error(
            f"Subject description cannot exceed "
            f"{description_max_length} characters."
        )

    # ------------------------------------------------------
    # SUBJECT STATUS VALIDATION
    # ------------------------------------------------------

    if subject_status not in {"draft", "published"}:
        return show_edit_error(
            "Please select a valid publishing status."
        )

    # ------------------------------------------------------
    # THUMBNAIL VALIDATION
    # ------------------------------------------------------

    # No replacement file means the existing thumbnail
    # will remain unchanged.

    if new_thumbnail:

        extension = (
            new_thumbnail.name.rsplit(".", 1)[-1].lower()
            if "." in new_thumbnail.name
            else ""
        )

        if extension not in allowed_extensions:
            return show_edit_error(
                "Only JPG, JPEG, PNG and WEBP images are allowed."
            )

        if new_thumbnail.size > maximum_file_size:
            return show_edit_error(
                "Subject thumbnail must not exceed 5 MB."
            )

        try:
            new_thumbnail.seek(0)

            with Image.open(new_thumbnail) as uploaded_image:

                actual_format = uploaded_image.format

                expected_format = extension_to_format[extension]

                if actual_format != expected_format:
                    raise ValueError(
                        "Image extension and content do not match."
                    )

                uploaded_image.verify()

            new_thumbnail.seek(0)

        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
        ):

            try:
                new_thumbnail.seek(0)

            except (AttributeError, OSError):
                pass

            return show_edit_error(
                "Please upload a valid image. The selected file "
                "must match its JPG, JPEG, PNG or WEBP extension."
            )

        new_thumbnail.seek(0)

    # ------------------------------------------------------
    # SAVE SUBJECT
    # ------------------------------------------------------

    try:

        with transaction.atomic():

            subject.batch = batch
            subject.subject_name = subject_name
            subject.subject_description = subject_description
            subject.subject_status = subject_status

            if new_thumbnail:
                subject.subject_thumbnail = new_thumbnail

            subject.save()

    except IntegrityError:
        return show_edit_error(
            "A subject with this name already exists "
            "in the selected batch."
        )

    # ------------------------------------------------------
    # SUCCESS MESSAGE AND REDIRECT
    # ------------------------------------------------------

    messages.success(
        request,
        "Subject updated successfully."
    )

    if return_to_batch:
        return redirect(
            "batch_subjects",
            batch_id=batch.id
        )

    return redirect("admin_subjects")


@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def delete_subject_view(request, subject_id):

    # --------------------------------------------------
    # GET SUBJECT
    # --------------------------------------------------

    subject = get_object_or_404(
        Subject,
        id=subject_id,
    )

    # --------------------------------------------------
    # DETERMINE RETURN LOCATION
    # --------------------------------------------------

    requested_return_batch_id = (
        request.POST.get("return_batch_id")
        or request.GET.get("return_batch_id")
        or ""
    ).strip()

    return_to_batch = (
        requested_return_batch_id
        and requested_return_batch_id == str(subject.batch_id)
    )

    return_batch_id = (
        subject.batch_id if return_to_batch else ""
    )

    # --------------------------------------------------
    # CHECK EXISTING CHAPTERS
    # --------------------------------------------------

    from courses.models import CourseChapter

    chapter_count = CourseChapter.objects.filter(
        subject=subject
    ).count()

    context = {
        "subject": subject,
        "chapter_count": chapter_count,
        "has_chapters": chapter_count > 0,
        "return_to_batch": bool(return_to_batch),
        "return_batch_id": return_batch_id,
    }

    # --------------------------------------------------
    # HANDLE DELETE REQUEST
    # --------------------------------------------------

    if request.method == "POST":

        # --------------------------------------------------
        # BLOCK DELETION IF CHAPTERS EXIST
        # --------------------------------------------------

        if chapter_count > 0:

            messages.error(
                request,
                (
                    f'Cannot delete "{subject.subject_name}". '
                    f'This subject contains {chapter_count} '
                    'chapter(s). Delete all chapters first '
                    'before deleting this subject.'
                )
            )

            return render(
                request,
                "admins/subjects/delete_subject.html",
                context,
            )

        # --------------------------------------------------
        # CONFIRM SUBJECT NAME
        # --------------------------------------------------

        confirm_name = request.POST.get(
            "confirm_name",
            "",
        ).strip()

        if confirm_name != subject.subject_name:

            messages.error(
                request,
                "Subject name does not match. Please enter the exact subject name.",
            )

            return render(
                request,
                "admins/subjects/delete_subject.html",
                context,
            )

        # --------------------------------------------------
        # DELETE SUBJECT
        # --------------------------------------------------

        subject_name = subject.subject_name
        subject_batch_id = subject.batch_id

        subject.delete()

        messages.success(
            request,
            f'Subject "{subject_name}" deleted successfully.',
        )

        # --------------------------------------------------
        # REDIRECT TO ORIGINAL LISTING
        # --------------------------------------------------

        if return_to_batch:

            return redirect(
                "batch_subjects",
                batch_id=subject_batch_id,
            )

        return redirect("admin_subjects")

    # --------------------------------------------------
    # DISPLAY DELETE CONFIRMATION PAGE
    # --------------------------------------------------

    return render(
        request,
        "admins/subjects/delete_subject.html",
        context,
    )


@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)


@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def admin_teachers(request):
    """
    Admin teacher listing.

    Supports:
    - Search by teacher ID, name, email, phone and username.
    - Filter by account status, batch and subject.
    - Sort teachers.
    - Paginate 12 teachers per page.
    - Show unfiltered summary counts.
    """

    # --------------------------------------------------
    # READ SEARCH AND FILTER VALUES
    # --------------------------------------------------
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "all").strip().lower()
    selected_batch = request.GET.get("batch", "").strip()
    selected_subject = request.GET.get("subject", "").strip()
    sort = request.GET.get("sort", "latest").strip().lower()

    # --------------------------------------------------
    # BASE QUERY
    # --------------------------------------------------
    teachers = (
        Teacher.objects
        .select_related("user")
        .annotate(
            batch_count=Count(
                "assigned_batches",
                filter=Q(assigned_batches__is_active=True),
                distinct=True,
            )
        )
    )

    # --------------------------------------------------
    # SEARCH
    # --------------------------------------------------
    if search:
        teachers = teachers.filter(
            Q(full_name__icontains=search)
            | Q(email__icontains=search)
            | Q(phone_number__icontains=search)
            | Q(user__username__icontains=search)
            | Q(teacher_id__icontains=search)
        )

    # --------------------------------------------------
    # STATUS FILTER
    # --------------------------------------------------
    if status == "active":
        teachers = teachers.filter(is_blocked=False)
    elif status == "blocked":
        teachers = teachers.filter(is_blocked=True)
    else:
        status = "all"

    # --------------------------------------------------
    # REAL BATCH OPTIONS
    # --------------------------------------------------
    batches = Batch.objects.order_by("batch_name")

    valid_batch_ids = set(
        batches.values_list("pk", flat=True)
    )

    if selected_batch:
        if (
            selected_batch.isdigit()
            and int(selected_batch) in valid_batch_ids
        ):
            batch_id = int(selected_batch)

            teachers = teachers.filter(
                assigned_batches__batch_id=batch_id,
                assigned_batches__is_active=True,
            )
        else:
            selected_batch = ""

    # --------------------------------------------------
    # REAL SUBJECT OPTIONS
    # When a batch is selected, show its subjects.
    # Otherwise, show subjects from all batches.
    # --------------------------------------------------
    subjects = (
        Subject.objects
        .select_related("batch")
        .order_by("batch__batch_name", "subject_name")
    )

    if selected_batch:
        subjects = subjects.filter(
            batch_id=int(selected_batch)
        )

    # --------------------------------------------------
    # SUBJECT FILTER
    # Works with or without a selected batch.
    # --------------------------------------------------
    valid_subject_ids = set(
        subjects.values_list("pk", flat=True)
    )

    if selected_subject:
        if (
            selected_subject.isdigit()
            and int(selected_subject) in valid_subject_ids
        ):
            subject_id = int(selected_subject)

            subject_assignments = Q(
                assigned_subjects__subject_id=subject_id,
                assigned_subjects__is_active=True,
            )

            if selected_batch:
                subject_assignments &= Q(
                    assigned_subjects__batch_id=int(selected_batch)
                )

            teachers = teachers.filter(
                subject_assignments
            )
        else:
            selected_subject = ""

    # Avoid duplicate teachers when multiple assignments match.
    teachers = teachers.distinct()

    # --------------------------------------------------
    # SORTING
    # Keep existing supported sort options.
    # --------------------------------------------------
    if sort == "oldest":
        teachers = teachers.order_by("created_at", "pk")

    elif sort == "a-z":
        teachers = teachers.order_by("full_name", "pk")

    elif sort == "z-a":
        teachers = teachers.order_by("-full_name", "pk")

    elif sort == "experience-high":
        teachers = teachers.order_by(
            "-experience", "full_name", "pk"
        )

    elif sort == "experience-low":
        teachers = teachers.order_by(
            "experience", "full_name", "pk"
        )

    else:
        sort = "latest"
        teachers = teachers.order_by("-created_at", "-pk")

    # --------------------------------------------------
    # SUMMARY COUNTS
    # These do not change when filters are applied.
    # --------------------------------------------------
    total_teachers = Teacher.objects.count()

    active_teachers = Teacher.objects.filter(
        is_blocked=False
    ).count()

    blocked_teachers = Teacher.objects.filter(
        is_blocked=True
    ).count()

    assigned_batches_count = (
        TeacherBatch.objects
        .filter(is_active=True)
        .values("batch_id")
        .distinct()
        .count()
    )

    pending_profiles = Teacher.objects.filter(
        profile_completed=False
    ).count()

    # --------------------------------------------------
    # PAGINATION: 12 TEACHERS PER PAGE
    # --------------------------------------------------
    paginator = Paginator(teachers, 12)
    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    teacher_list = list(page_obj.object_list)

    # --------------------------------------------------
    # TEMPLATE CONTEXT
    # --------------------------------------------------
    context = {
        "teachers": teacher_list,
        "page_obj": page_obj,

        "search": search,
        "status": status,
        "selected_batch": selected_batch,
        "selected_subject": selected_subject,
        "sort": sort,

        "batches": batches,
        "subjects": subjects,

        "total_teachers": total_teachers,
        "active_teachers": active_teachers,
        "blocked_teachers": blocked_teachers,
        "assigned_batches_count": assigned_batches_count,
        "pending_profiles": pending_profiles,
    }

    return render(
        request,
        "admins/teachers/teachers.html",
        context,
    )


@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def create_teacher_view(request):

    if request.method != "POST":
        return render(
            request,
            "admins/teachers/create_teacher.html",
        )

    email = request.POST.get("email", "").strip().lower()
    phone = request.POST.get("phone_number", "").strip()

    # --------------------------------------------------
    # 1. Validate required fields
    # --------------------------------------------------

    if not email or not phone:
        messages.error(
            request,
            "Email and phone number are required.",
        )
        return redirect("create_teacher")

    # --------------------------------------------------
    # 2. Validate email format
    # --------------------------------------------------

    try:
        validate_email(email)
    except ValidationError:
        messages.error(
            request,
            "Please enter a valid email address.",
        )
        return redirect("create_teacher")

    # --------------------------------------------------
    # 3. Validate Indian mobile number
    # --------------------------------------------------

    if not re.fullmatch(r"[6-9]\d{9}", phone):
        messages.error(
            request,
            "Enter a valid 10-digit Indian mobile number.",
        )
        return redirect("create_teacher")

    # --------------------------------------------------
    # 4. Check duplicate email and username
    # --------------------------------------------------

    if User.objects.filter(email__iexact=email).exists():
        messages.error(
            request,
            "An account with this email already exists.",
        )
        return redirect("create_teacher")

    if User.objects.filter(username__iexact=email).exists():
        messages.error(
            request,
            "This username is already in use.",
        )
        return redirect("create_teacher")

    if Teacher.objects.filter(email__iexact=email).exists():
        messages.error(
            request,
            "A teacher profile with this email already exists.",
        )
        return redirect("create_teacher")

    if Teacher.objects.filter(phone_number=phone).exists():
        messages.error(
            request,
            "This phone number is already registered to a teacher.",
        )
        return redirect("create_teacher")

    # --------------------------------------------------
    # 5. Create account and profile atomically
    # --------------------------------------------------

    password = secrets.token_urlsafe(16)

    try:
        with transaction.atomic():

            user = User.objects.create_user(
                username=email,
                email=email,
                password=password,
            )

            teacher = Teacher.objects.create(
                user=user,
                full_name=email.split("@")[0],
                email=email,
                phone_number=phone,
                created_by=request.user,
                is_first_login=True,
            )

    except IntegrityError:
        logging.exception(
            "Database uniqueness error while creating a teacher."
        )

        messages.error(
            request,
            (
                "The teacher could not be created because "
                "some information conflicts with an existing record. "
                "Check the email and phone number and try again."
            ),
        )
        return redirect("create_teacher")

    except Exception:
        logging.exception(
            "Unexpected error while creating a teacher account."
        )

        messages.error(
            request,
            (
                "Unable to create the teacher account right now. "
                "Please try again. If the problem continues, "
                "check the server error log."
            ),
        )
        return redirect("create_teacher")

    # --------------------------------------------------
    # 6. Send login details after the database commit
    # --------------------------------------------------

    try:
        send_mail(
            subject="NeoLearn Teacher Login Details",
            message=(
                "Welcome to NeoLearn Teacher Portal.\n\n"
                "Your teacher account has been created.\n\n"
                "Login URL:\n"
                "http://127.0.0.1:8000/teacher/login/\n\n"
                f"Username: {user.username}\n"
                f"Temporary password: {password}\n\n"
                "Please change your password after logging in."
            ),
            from_email=None,
            recipient_list=[email],
            fail_silently=False,
        )

    except Exception:
        logging.exception(
            "Teacher account created, but welcome email failed. "
            "Teacher ID: %s",
            teacher.pk,
        )

        messages.warning(
            request,
            (
                "The teacher account was created, but the email "
                "could not be sent. Do not create the account again. "
                "Use the admin credential-reset workflow to issue "
                "new temporary login details."
            ),
        )

        return redirect("admin_teachers")

    messages.success(
        request,
        "Teacher created successfully. Login details were emailed.",
    )

    return redirect("admin_teachers")


# ==========================================================
# ADMIN TEACHER DETAILED VIEW
# ==========================================================

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def admin_teacher_detail_view(request, teacher_id):
    teacher = get_object_or_404(
        Teacher.objects.select_related("user"),
        pk=teacher_id,
    )

    teacher_batches = (
        TeacherBatch.objects
        .filter(teacher=teacher, is_active=True)
        .select_related("batch")
        .order_by("batch__batch_name")
    )

    teacher_subjects = (
        TeacherSubject.objects
        .filter(teacher=teacher, is_active=True)
        .select_related("batch", "subject")
        .order_by("batch__batch_name", "subject__subject_name")
    )

    context = {
        "teacher": teacher,
        "teacher_batches": teacher_batches,
        "teacher_subjects": teacher_subjects,
    }

    return render(
        request,
        "admins/teachers/teacher_detail.html",
        context,
    )


# ==========================================================
# ADMIN EDIT TEACHER PROFILE
# ==========================================================


@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
@require_POST
def admin_edit_teacher_view(request, teacher_id):
    """
    Update only a teacher's account credentials from the
    teacher-list edit popup.

    Editable fields:
    - Username
    - Email
    - Optional new password
    - Confirm password

    Returns JSON for popup-based form submission.
    """

    def error_response(errors, message="Please correct the errors below."):
        return JsonResponse(
            {
                "success": False,
                "message": message,
                "errors": errors,
            },
            status=400,
        )

    # --------------------------------------------------
    # GET TEACHER AND LINKED USER
    # --------------------------------------------------
    teacher = get_object_or_404(
        Teacher.objects.select_related("user"),
        pk=teacher_id,
    )

    user = teacher.user

    # --------------------------------------------------
    # READ FORM VALUES
    # --------------------------------------------------
    username = request.POST.get("username", "").strip()
    email = request.POST.get("email", "").strip()
    new_password = request.POST.get("new_password", "")
    confirm_password = request.POST.get("confirm_password", "")

    errors = {}

    # --------------------------------------------------
    # USERNAME VALIDATION
    # --------------------------------------------------
    if not username:
        errors["username"] = "Username is required."

    elif len(username) > 150:
        errors["username"] = (
            "Username cannot exceed 150 characters."
        )

    elif User.objects.filter(
        username__iexact=username
    ).exclude(
        pk=user.pk
    ).exists():
        errors["username"] = (
            "This username is already in use."
        )

    # --------------------------------------------------
    # EMAIL VALIDATION
    # --------------------------------------------------
    if not email:
        errors["email"] = "Email address is required."

    else:
        try:
            validate_email(email)
        except ValidationError:
            errors["email"] = (
                "Enter a valid email address."
            )

        if "email" not in errors:
            if User.objects.filter(
                email__iexact=email
            ).exclude(
                pk=user.pk
            ).exists():
                errors["email"] = (
                    "This email is already used by another account."
                )

            elif Teacher.objects.filter(
                email__iexact=email
            ).exclude(
                pk=teacher.pk
            ).exists():
                errors["email"] = (
                    "This email is already used by another teacher."
                )

    # --------------------------------------------------
    # PASSWORD VALIDATION
    # Password is optional: blank means keep current password.
    # --------------------------------------------------
    if new_password:
        if len(new_password) < 8:
            errors["new_password"] = (
                "Password must contain at least 8 characters."
            )

        elif not re.search(r"[A-Z]", new_password):
            errors["new_password"] = (
                "Password must contain at least one uppercase letter."
            )

        elif not re.search(r"[a-z]", new_password):
            errors["new_password"] = (
                "Password must contain at least one lowercase letter."
            )

        elif not re.search(r"[^A-Za-z0-9]", new_password):
            errors["new_password"] = (
                "Password must contain at least one special character."
            )

        if new_password != confirm_password:
            errors["confirm_password"] = (
                "Password and confirmation do not match."
            )

    elif confirm_password:
        errors["confirm_password"] = (
            "Enter a new password before confirming it."
        )

    # Return validation errors without saving anything.
    if errors:
        return error_response(errors)

    # --------------------------------------------------
    # SAVE ACCOUNT FIELDS ATOMICALLY
    # --------------------------------------------------
    try:
        with transaction.atomic():
            user.username = username
            user.email = email

            if new_password:
                user.set_password(new_password)

            user.save(
                update_fields=[
                    "username",
                    "email",
                    "password",
                ]
            )

            teacher.email = email
            teacher.save(update_fields=["email"])

    except IntegrityError:
        logging.exception(
            "Teacher account update failed due to a database "
            "uniqueness conflict. Teacher ID: %s",
            teacher.pk,
        )

        return error_response(
            {
                "general": (
                    "These account details conflict with an existing "
                    "record. Please check the username and email."
                )
            },
            "Unable to save the account details.",
        )

    except Exception:
        logging.exception(
            "Unexpected error updating teacher account. "
            "Teacher ID: %s",
            teacher.pk,
        )

        return JsonResponse(
            {
                "success": False,
                "message": (
                    "An unexpected error occurred. Please try again."
                ),
                "errors": {},
            },
            status=500,
        )

    return JsonResponse(
        {
            "success": True,
            "message": "Teacher account updated successfully.",
            "teacher": {
                "id": teacher.pk,
                "username": user.username,
                "email": user.email,
            },
        }
    )


@login_required(login_url="admin_signin")
@admin_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def admin_assign_teacher_batch(request, teacher_id):

    teacher = get_object_or_404(
        Teacher,
        id=teacher_id
    )

    batches = Batch.objects.filter(
        batch_status="published"
    ).order_by("batch_name")

    selected_batch = None
    subjects = Subject.objects.none()
    assigned_subject_ids = []

    # =====================================================
    # SAVE ASSIGNMENT
    # =====================================================

    if request.method == "POST":

        batch_id = request.POST.get("batch")
        subject_ids = request.POST.getlist("subjects")

        # -------------------------------
        # Batch Validation
        # -------------------------------

        if not batch_id:

            messages.error(
                request,
                "Please select a batch."
            )

            return redirect(
                "admin_assign_teacher_batch",
                teacher_id=teacher.id
            )

        # -------------------------------
        # Subject Validation
        # -------------------------------

        if len(subject_ids) == 0:

            messages.error(
                request,
                "Please select at least one subject."
            )

            return redirect(
                "admin_assign_teacher_batch",
                teacher_id=teacher.id
            )

        selected_batch = get_object_or_404(
            Batch,
            id=batch_id,
            batch_status="published"
        )

        # -------------------------------
        # Validate Selected Subjects
        # -------------------------------

        selected_subjects = Subject.objects.filter(
            id__in=subject_ids,
            batch=selected_batch,
            subject_status="published"
        )

        if selected_subjects.count() != len(subject_ids):

            messages.error(
                request,
                "Invalid subject selection."
            )

            return redirect(
                "admin_assign_teacher_batch",
                teacher_id=teacher.id
            )

        # -------------------------------
        # Save / Reactivate Teacher Batch
        # -------------------------------

        TeacherBatch.objects.update_or_create(
            teacher=teacher,
            batch=selected_batch,
            defaults={
                "assigned_by": request.user,
                "is_active": True,
            }
        )

        # -------------------------------
        # Save / Reactivate Subjects
        # -------------------------------

        for subject in selected_subjects:

            TeacherSubject.objects.update_or_create(
                teacher=teacher,
                batch=selected_batch,
                subject=subject,
                defaults={
                    "assigned_by": request.user,
                    "is_active": True,
                }
            )

        # -------------------------------
        # Deactivate Unchecked Subjects
        # -------------------------------

        TeacherSubject.objects.filter(
            teacher=teacher,
            batch=selected_batch,
            is_active=True
        ).exclude(
            subject_id__in=subject_ids
        ).update(
            is_active=False
        )

        messages.success(
            request,
            "Batch and subjects assigned successfully."
        )

        return redirect(
            "admin_teacher_assignments",
            teacher_id=teacher.id
        )

    # =====================================================
    # LOAD SUBJECTS
    # =====================================================

    batch_id = request.GET.get("batch")

    if batch_id:

        selected_batch = get_object_or_404(
            Batch,
            id=batch_id,
            batch_status="published"
        )

        subjects = Subject.objects.filter(
            batch=selected_batch,
            subject_status="published"
        ).order_by("subject_name")

        assigned_subject_ids = list(
            TeacherSubject.objects.filter(
                teacher=teacher,
                batch=selected_batch,
                is_active=True
            ).values_list(
                "subject_id",
                flat=True
            )
        )

    context = {
        "teacher": teacher,
        "batches": batches,
        "selected_batch": selected_batch,
        "subjects": subjects,
        "assigned_subject_ids": assigned_subject_ids,
    }

    return render(
        request,
        "admins/teachers/assign_batch.html",
        context,
    )


@login_required(login_url="admin_signin")
@admin_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def admin_teacher_assignments(request, teacher_id):

    teacher = get_object_or_404(
        Teacher,
        id=teacher_id,
    )

    teacher_batches = (
        TeacherBatch.objects.filter(
            teacher=teacher,
            is_active=True,
        )
        .select_related("batch")
        .order_by("-assigned_at")
    )

    total_subjects = 0

    for assignment in teacher_batches:

        assignment.subject_count = TeacherSubject.objects.filter(
            teacher=teacher,
            batch=assignment.batch,
            is_active=True,
        ).count()

        assignment.teacher_count = TeacherBatch.objects.filter(
            batch=assignment.batch,
            is_active=True,
        ).count()

        total_subjects += assignment.subject_count

    context = {
        "teacher": teacher,
        "teacher_batches": teacher_batches,
        "total_subjects": total_subjects,
    }

    return render(
        request,
        "admins/teachers/manage_assignments.html",
        context,
    )



@login_required(login_url="admin_signin")
@admin_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def admin_view_teacher_subjects(request, teacher_id, batch_id):

    teacher = get_object_or_404(
        Teacher,
        id=teacher_id,
    )

    batch = get_object_or_404(
        Batch,
        id=batch_id,
    )

    assigned_subjects = (
        TeacherSubject.objects.filter(
            teacher=teacher,
            batch=batch,
            is_active=True,
        )
        .select_related("subject")
        .order_by("subject__subject_name")
    )

    # Keep the existing teacher count unchanged.
    for assignment in assigned_subjects:
        assignment.teacher_count = TeacherSubject.objects.filter(
            subject=assignment.subject,
            is_active=True,
        ).count()

        # Count chapters for this particular subject in this batch.
        assignment.chapter_count = CourseChapter.objects.filter(
            batch=batch,
            subject=assignment.subject,
        ).count()

    subject_count = assigned_subjects.count()

    # Keep the existing batch teacher count unchanged.
    batch_teacher_count = TeacherBatch.objects.filter(
        batch=batch,
        is_active=True,
    ).count()

    # Keep the existing published-subject count unchanged.
    published_subject_count = Subject.objects.filter(
        batch=batch,
        subject_status="published",
    ).count()

    # Count all chapters belonging to this batch.
    total_chapter_count = CourseChapter.objects.filter(
        batch=batch,
    ).count()

    context = {
        "teacher": teacher,
        "batch": batch,
        "assigned_subjects": assigned_subjects,
        "subject_count": subject_count,
        "batch_teacher_count": batch_teacher_count,
        "published_subject_count": published_subject_count,
        "total_chapter_count": total_chapter_count,
    }

    return render(
        request,
        "admins/teachers/view_subjects.html",
        context,
    )

@login_required(login_url="admin_signin")
@admin_required
@require_POST
def admin_remove_teacher_subject(request, assignment_id):

    assignment = get_object_or_404(
        TeacherSubject,
        id=assignment_id,
        is_active=True,
    )

    teacher_id = assignment.teacher.id
    batch_id = assignment.batch.id

    assignment.delete()

    messages.success(
        request,
        "Subject access removed successfully.",
    )

    return redirect(
        "admin_view_teacher_subjects",
        teacher_id=teacher_id,
        batch_id=batch_id,
    )


@login_required(login_url="admin_signin")
@admin_required
@require_POST
def admin_remove_teacher_batch(request, assignment_id):

    assignment = get_object_or_404(
        TeacherBatch,
        id=assignment_id,
        is_active=True,
    )

    teacher_id = assignment.teacher.id

    TeacherSubject.objects.filter(
        teacher=assignment.teacher,
        batch=assignment.batch,
        is_active=True,
    ).delete()

    assignment.delete()

    messages.success(
        request,
        "Batch access removed successfully.",
    )

    return redirect(
        "admin_teacher_assignments",
        teacher_id=teacher_id,
    )

# ======================================================
# BLOCK TEACHER
# ======================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
def admin_block_teacher(request, teacher_id):

    teacher = get_object_or_404(
        Teacher,
        id=teacher_id,
    )

    teacher.is_blocked = True
    teacher.save(update_fields=["is_blocked"])

    messages.success(
        request,
        f"{teacher.full_name} has been blocked successfully.",
    )

    return redirect("admin_teachers")


# ======================================================
# UNBLOCK TEACHER
# ======================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
def admin_unblock_teacher(request, teacher_id):

    teacher = get_object_or_404(
        Teacher,
        id=teacher_id,
    )

    teacher.is_blocked = False
    teacher.save(update_fields=["is_blocked"])

    messages.success(
        request,
        f"{teacher.full_name} has been unblocked successfully.",
    )

    return redirect("admin_teachers")


# ======================================================
# DELETE TEACHER
# ======================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
def admin_delete_teacher(request, teacher_id):

    teacher = get_object_or_404(
        Teacher,
        id=teacher_id,
    )

    teacher_name = teacher.full_name
    user = teacher.user

    teacher.delete()

    if user:
        user.delete()

    messages.success(
        request,
        f"{teacher_name} has been deleted successfully.",
    )

    return redirect("admin_teachers")

@login_required(login_url="admin_signin")
@admin_required
def get_teacher_batches_data(request, teacher_id):
    """Get teacher's assigned batches and subjects"""
    teacher = get_object_or_404(Teacher, id=teacher_id)

    teacher_batches = TeacherBatch.objects.filter(
        teacher=teacher,
        is_active=True
    ).select_related('batch')

    data = {
        'batches': []
    }

    for tb in teacher_batches:
        subjects = TeacherSubject.objects.filter(
            teacher=teacher,
            batch=tb.batch,
            is_active=True
        ).select_related('subject')

        batch_data = {
            'batch_name': tb.batch.batch_name,
            'subject_count': subjects.count(),
            'student_count': 0,
            'subjects': [s.subject.subject_name for s in subjects]
        }
        data['batches'].append(batch_data)

    return JsonResponse(data)

# ==========================================================
# COUPON MANAGEMENT
# ==========================================================
# Multi Checkout pricing/eligibility is calculated in helpers.py.
# Views only receive validated data and save/update the coupon.


# ==========================================================
# COUPON LISTING
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_coupons_view(request):
    """
    Display the Admin Coupons page.

    Search, filtering, sorting, pagination and statistics
    are handled by helpers.py.
    """

    context = get_coupon_listing_context(
        request
    )

    return render(
        request,
        "admins/coupons/coupons.html",
        context,
    )


# ==========================================================
# CREATE COUPON
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def create_coupon_view(request):
    """
    Create a new coupon.

    Validation and data preparation are handled by
    helpers.py.
    """

    # ------------------------------------------------------
    # GET
    # ------------------------------------------------------

    if request.method == "GET":

        context = build_coupon_form_context(
            request=request,
            coupon=None,
            form_data=None,
        )

        return render(
            request,
            "admins/coupons/create_coupon.html",
            context,
        )

    # ------------------------------------------------------
    # POST VALIDATION
    # ------------------------------------------------------

    data, errors = parse_and_validate_coupon(
        request=request,
        coupon=None,
    )

    # ------------------------------------------------------
    # VALIDATION ERRORS
    # ------------------------------------------------------

    if errors:

        add_coupon_errors_to_messages(
            request,
            errors,
        )

        context = build_coupon_form_context(
            request=request,
            coupon=None,
            form_data=request.POST,
        )

        return render(
            request,
            "admins/coupons/create_coupon.html",
            context,
        )

    # ------------------------------------------------------
    # SAVE
    # ------------------------------------------------------

    try:

        with transaction.atomic():

            coupon = create_coupon_instance(
                data
            )

            save_coupon_batch_rules(
                coupon=coupon,
                coupon_type=data["coupon_type"],
                selected_batch=data.get(
                    "selected_batch"
                ),
                enabled_batch_ids=data.get(
                    "enabled_batch_ids"
                ),
            )

        messages.success(
            request,
            f"Coupon {coupon.code} created successfully.",
        )

        return redirect(
            "admin_coupons"
        )

    except ValidationError as exc:

        add_coupon_errors_to_messages(
            request,
            exc.messages,
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            "Unable to create coupon. Please try again.",
        )

    # ------------------------------------------------------
    # RE-RENDER AFTER SAVE ERROR
    # ------------------------------------------------------

    context = build_coupon_form_context(
        request=request,
        coupon=None,
        form_data=request.POST,
    )

    return render(
        request,
        "admins/coupons/create_coupon.html",
        context,
    )


# ==========================================================
# EDIT COUPON
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def edit_coupon_view(request, coupon_id):
    """
    Edit an existing coupon.

    Existing usage information is preserved.
    """

    # ------------------------------------------------------
    # GET COUPON
    # ------------------------------------------------------

    coupon = get_object_or_404(
        Coupon,
        id=coupon_id,
    )

    # ------------------------------------------------------
    # GET
    # ------------------------------------------------------

    if request.method == "GET":

        context = build_coupon_form_context(
            request=request,
            coupon=coupon,
            form_data=None,
        )

        return render(
            request,
            "admins/coupons/edit_coupon.html",
            context,
        )

    # ------------------------------------------------------
    # POST VALIDATION
    # ------------------------------------------------------

    data, errors = parse_and_validate_coupon(
        request=request,
        coupon=coupon,
    )

    # ------------------------------------------------------
    # VALIDATION ERRORS
    # ------------------------------------------------------

    if errors:

        add_coupon_errors_to_messages(
            request,
            errors,
        )

        context = build_coupon_form_context(
            request=request,
            coupon=coupon,
            form_data=request.POST,
        )

        return render(
            request,
            "admins/coupons/edit_coupon.html",
            context,
        )

    # ------------------------------------------------------
    # UPDATE
    # ------------------------------------------------------

    try:

        with transaction.atomic():

            locked_coupon = (
                Coupon.objects
                .select_for_update()
                .get(
                    id=coupon.id
                )
            )

            update_coupon_instance(
                locked_coupon,
                data,
            )

            save_coupon_batch_rules(
                coupon=locked_coupon,
                coupon_type=data["coupon_type"],
                selected_batch=data.get(
                    "selected_batch"
                ),
                enabled_batch_ids=data.get(
                    "enabled_batch_ids"
                ),
            )

            coupon = locked_coupon

        messages.success(
            request,
            f"Coupon {coupon.code} updated successfully.",
        )

        return redirect(
            "admin_coupons"
        )

    except ValidationError as exc:

        add_coupon_errors_to_messages(
            request,
            exc.messages,
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            "Unable to update coupon. Please try again.",
        )

    # ------------------------------------------------------
    # RE-RENDER AFTER UPDATE ERROR
    # ------------------------------------------------------

    context = build_coupon_form_context(
        request=request,
        coupon=coupon,
        form_data=request.POST,
    )

    return render(
        request,
        "admins/coupons/edit_coupon.html",
        context,
    )


# ==========================================================
# ACTIVATE / DEACTIVATE COUPON
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def toggle_coupon_status_view(
    request,
    coupon_id,
):
    """
    Activate or deactivate a coupon.

    POST only.
    """

    try:

        with transaction.atomic():

            coupon = (
                Coupon.objects
                .select_for_update()
                .get(
                    id=coupon_id
                )
            )

            toggle_coupon_status(
                coupon
            )

            coupon.refresh_from_db()

        if coupon.is_active:

            messages.success(
                request,
                f"Coupon {coupon.code} activated successfully.",
            )

        else:

            messages.success(
                request,
                f"Coupon {coupon.code} deactivated successfully.",
            )

    except Coupon.DoesNotExist:

        messages.error(
            request,
            "Coupon not found.",
        )

    except ValidationError as exc:

        add_coupon_errors_to_messages(
            request,
            exc.messages,
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            "Unable to change coupon status.",
        )

    return redirect(
        "admin_coupons"
    )


# ==========================================================
# DELETE COUPON
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def delete_coupon_view(
    request,
    coupon_id,
):
    """
    Permanently delete a coupon only when it has never
    been used.

    Used coupons are retained for historical integrity.
    """

    coupon = get_object_or_404(
        Coupon,
        id=coupon_id,
    )

    # ------------------------------------------------------
    # DELETE PERMISSION CHECK
    # ------------------------------------------------------

    if not can_delete_coupon(
        coupon
    ):

        messages.error(
            request,
            (
                f"Coupon {coupon.code} has already been "
                f"used {coupon.used_count} time(s) and "
                "cannot be deleted. Deactivate it instead."
            ),
        )

        return redirect(
            "admin_coupons"
        )

    coupon_code = coupon.code

    # ------------------------------------------------------
    # DELETE WITH ROW LOCK
    # ------------------------------------------------------

    try:

        with transaction.atomic():

            locked_coupon = (
                Coupon.objects
                .select_for_update()
                .get(
                    id=coupon.id
                )
            )

            if not can_delete_coupon(
                locked_coupon
            ):

                messages.error(
                    request,
                    (
                        f"Coupon {locked_coupon.code} has "
                        "already been used and cannot be deleted."
                    ),
                )

                return redirect(
                    "admin_coupons"
                )

            delete_coupon(
                locked_coupon
            )

        messages.success(
            request,
            f"Coupon {coupon_code} deleted successfully.",
        )

    except Coupon.DoesNotExist:

        messages.error(
            request,
            "Coupon not found.",
        )

    except ValidationError as exc:

        add_coupon_errors_to_messages(
            request,
            exc.messages,
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            "Unable to delete coupon. Please try again.",
        )

    return redirect(
        "admin_coupons"
    )

# ==========================================================
# ORDER MANAGEMENT
# ==========================================================


@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_orders_view(request):
    """
    Display the Admin Order Management listing.

    Search, filters, summary statistics and pagination
    are handled by helpers.py.
    """

    context = get_admin_order_listing_context(
        request
    )

    return render(
        request,
        "admins/orders/order_list.html",
        context,
    )


# ==========================================================
# ADMIN ORDER DETAIL
# ==========================================================


@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_order_detail_view(
    request,
    order_id,
):
    """
    Display the complete Admin Order Details page.

    All order-detail preparation is handled by helpers.py.
    """

    order = get_admin_order_detail(
        order_id
    )

    return render(
        request,
        "admins/orders/order_detail.html",
        {
            "order": order,

            # ==================================================
            # REFUND INFORMATION
            # ==================================================

            "refunds": getattr(
                order,
                "admin_refunds",
                [],
            ),

            "refunded_amount": getattr(
                order,
                "admin_refunded_amount",
                Decimal("0.00"),
            ),

            "net_paid": getattr(
                order,
                "admin_net_paid",
                order.final_amount,
            ),

            "refund_count": getattr(
                order,
                "admin_refund_count",
                0,
            ),

            "timeline_events": getattr(
                order,
                "admin_timeline_events",
                [],
            ),
        },
    )

# ==========================================================
# CREATE / RESTORE TEST PAYMENT ACCESS
# ==========================================================


@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_create_test_payment_scenario_view(
    request,
    order_id,
):
    """
    Create or restore a paid payment state for Admin Order
    Management testing.

    This action supports TWO payment situations:

        1. SCENARIO payment
           -> No real Razorpay payment ID
           -> Used for local testing

        2. REAL RAZORPAY payment
           -> Existing real Razorpay payment ID
           -> Existing real payment is preserved
           -> Never converted into SCENARIO

    Purpose:

        This action is used to test/recover the complete:

            Payment
                ->
            Order
                ->
            Student Access

        workflow.

    Important rules:

        - A real Razorpay payment ID is NEVER removed.
        - A real Razorpay payment is NEVER converted into
          a Scenario payment.
        - No fake Razorpay payment ID is created.
        - This action NEVER calls Razorpay.
        - REFUNDED purchases cannot be reactivated.
        - REFUNDED and PARTIALLY_REFUNDED orders remain protected.
        - REVOKED student access can be restored to ACTIVE.
    """

    # ------------------------------------------------------
    # LOCAL MODEL IMPORTS
    # ------------------------------------------------------

    from orders.models import (
        Order,
        Payment,
        Invoice,
        StudentBatchPurchase,
        OrderTimelineEvent,
    )

    try:

        with transaction.atomic():

            # --------------------------------------------------
            # LOCK ORDER
            # --------------------------------------------------

            order = (
                Order.objects
                .select_for_update()
                .get(
                    pk=order_id,
                )
            )

            # --------------------------------------------------
            # REFUND SAFETY
            # --------------------------------------------------

            if order.status in {
                Order.Status.REFUNDED,
                Order.Status.PARTIALLY_REFUNDED,
            }:

                messages.error(
                    request,
                    (
                        "A refunded or partially refunded "
                        "order cannot be restored through "
                        "the test payment action."
                    ),
                )

                return redirect(
                    "admin_order_detail",
                    order_id=order.id,
                )

            # --------------------------------------------------
            # ORDER STATES
            # --------------------------------------------------
            #
            # Scenario payments are allowed for:
            #
            #     PENDING
            #     PAYMENT_PROCESSING
            #     PAYMENT_FAILED
            #     CANCELLED
            #
            # A real already-paid order is also allowed so that
            # student access can be restored when the student
            # has already completed a real Razorpay payment.
            #
            # --------------------------------------------------

            allowed_statuses = {
                Order.Status.PENDING,
                Order.Status.PAYMENT_PROCESSING,
                Order.Status.PAYMENT_FAILED,
                Order.Status.CANCELLED,
                Order.Status.PAID,
            }

            if order.status not in allowed_statuses:

                messages.error(
                    request,
                    (
                        "This payment recovery action is not "
                        "available for the current order status."
                    ),
                )

                return redirect(
                    "admin_order_detail",
                    order_id=order.id,
                )

            # --------------------------------------------------
            # ORDER ITEMS
            # --------------------------------------------------

            order_items = list(
                order.items
                .select_related("batch")
                .all()
            )

            if not order_items:

                messages.error(
                    request,
                    "This order has no order items.",
                )

                return redirect(
                    "admin_order_detail",
                    order_id=order.id,
                )

            # --------------------------------------------------
            # GET PAYMENT
            # --------------------------------------------------

            payment = (
                Payment.objects
                .select_for_update()
                .filter(
                    order=order,
                )
                .first()
            )

            # --------------------------------------------------
            # DETERMINE PAYMENT TYPE
            # --------------------------------------------------

            is_real_razorpay_payment = (
                payment is not None
                and bool(
                    payment.razorpay_payment_id
                )
            )

            # --------------------------------------------------
            # CREATE PAYMENT IF MISSING
            # --------------------------------------------------

            if payment is None:

                payment = Payment.objects.create(
                    order=order,
                    payment_source=(
                        Payment.Source.SCENARIO
                    ),
                    razorpay_order_id=None,
                    razorpay_payment_id=None,
                    amount=order.final_amount,
                    currency=order.currency,
                    status=(
                        Payment.Status.CAPTURED
                    ),
                    captured_at=timezone.now(),
                    failure_reason="",
                )

                is_real_razorpay_payment = False

            # --------------------------------------------------
            # REAL RAZORPAY PAYMENT
            # --------------------------------------------------
            #
            # IMPORTANT:
            #
            # If a real Razorpay payment ID already exists,
            # preserve the payment exactly as a real payment.
            #
            # NEVER:
            #
            #     payment_source = SCENARIO
            #
            # NEVER:
            #
            #     razorpay_payment_id = None
            #
            # --------------------------------------------------

            elif is_real_razorpay_payment:

                # --------------------------------------------------
                # PRESERVE REAL RAZORPAY PAYMENT
                # --------------------------------------------------

                payment.payment_source = (
                    Payment.Source.RAZORPAY
                )

                payment.status = (
                    Payment.Status.CAPTURED
                )

                payment.amount = (
                    order.final_amount
                )

                payment.currency = (
                    order.currency
                )

                payment.captured_at = (
                    payment.captured_at
                    or timezone.now()
                )

                payment.failure_reason = ""

                # --------------------------------------------------
                # IMPORTANT:
                #
                # razorpay_payment_id is intentionally NOT changed.
                #
                # The real payment ID stays exactly as it is.
                # --------------------------------------------------

                payment.save(
                    update_fields=[
                        "payment_source",
                        "status",
                        "amount",
                        "currency",
                        "captured_at",
                        "failure_reason",
                        "updated_at",
                    ]
                )

            # --------------------------------------------------
            # EXISTING SCENARIO / NON-RAZORPAY PAYMENT
            # --------------------------------------------------

            else:

                payment.payment_source = (
                    Payment.Source.SCENARIO
                )

                payment.razorpay_payment_id = None

                payment.status = (
                    Payment.Status.CAPTURED
                )

                payment.amount = (
                    order.final_amount
                )

                payment.currency = (
                    order.currency
                )

                payment.captured_at = (
                    payment.captured_at
                    or timezone.now()
                )

                payment.failure_reason = ""

                payment.save(
                    update_fields=[
                        "payment_source",
                        "razorpay_payment_id",
                        "status",
                        "amount",
                        "currency",
                        "captured_at",
                        "failure_reason",
                        "updated_at",
                    ]
                )

            # --------------------------------------------------
            # MARK ORDER AS PAID
            # --------------------------------------------------

            order.status = (
                Order.Status.PAID
            )

            order.paid_at = (
                order.paid_at
                or timezone.now()
            )

            order.save(
                update_fields=[
                    "status",
                    "paid_at",
                    "updated_at",
                ]
            )

            # --------------------------------------------------
            # PAYMENT SUCCESS TIMELINE
            # --------------------------------------------------

            create_order_timeline_event(
                order=order,
                payment=payment,
                event_type=(
                    OrderTimelineEvent
                    .EventType
                    .PAYMENT_SUCCEEDED
                ),
                title="Payment Successful",
                description=(
                    "Payment was captured successfully."
                ),
                metadata={
                    "payment_source": (
                        payment.payment_source
                    ),
                    "amount": str(
                        payment.amount
                    ),
                    "currency": (
                        payment.currency
                    ),
                    "razorpay_payment_id": (
                        payment.razorpay_payment_id
                    ),
                },
            )

            # --------------------------------------------------
            # ENSURE INVOICE
            # --------------------------------------------------

            invoice = (
                Invoice.objects
                .filter(
                    order=order,
                )
                .first()
            )

            if invoice is None:

                Invoice.objects.create(
                    order=order,
                    subtotal=order.subtotal,
                    coupon_discount=(
                        order.total_coupon_discount
                    ),
                    total_discount=(
                        order.total_discount
                    ),
                    final_amount=(
                        order.final_amount
                    ),
                    currency=order.currency,
                )

            # --------------------------------------------------
            # GRANT / RESTORE STUDENT ACCESS
            # --------------------------------------------------

            for order_item in order_items:

                # --------------------------------------------------
                # FIND PURCHASE FOR THIS ORDER ITEM
                # --------------------------------------------------

                purchase = (
                    StudentBatchPurchase.objects
                    .filter(
                        order_item=order_item,
                    )
                    .first()
                )

                # --------------------------------------------------
                # CREATE PURCHASE IF MISSING
                # --------------------------------------------------

                if purchase is None:

                    existing_purchase = (
                        StudentBatchPurchase.objects
                        .filter(
                            student=order.user,
                            batch=order_item.batch,
                        )
                        .first()
                    )

                    # --------------------------------------------------
                    # EXISTING PURCHASE FOR SAME STUDENT + BATCH
                    # --------------------------------------------------

                    if existing_purchase is not None:

                        # --------------------------------------------------
                        # NEVER REACTIVATE REFUNDED PURCHASE
                        # --------------------------------------------------

                        if (
                            existing_purchase.status
                            == (
                                StudentBatchPurchase
                                .Status.REFUNDED
                            )
                        ):

                            messages.error(
                                request,
                                (
                                    "Access could not be granted "
                                    "because this batch already "
                                    "has a refunded purchase."
                                ),
                            )

                            raise ValueError(
                                "Refunded batch purchase conflict."
                            )

                        # --------------------------------------------------
                        # PREVENT DUPLICATE PURCHASE
                        # --------------------------------------------------

                        messages.error(
                            request,
                            (
                                "Access could not be granted "
                                "because this student already "
                                "has a purchase for one of the "
                                "batches in this order."
                            ),
                        )

                        raise ValueError(
                            "Existing student batch purchase conflict."
                        )

                    # --------------------------------------------------
                    # CREATE ACTIVE PURCHASE
                    # --------------------------------------------------

                    StudentBatchPurchase.objects.create(
                        student=order.user,
                        batch=order_item.batch,
                        order=order,
                        order_item=order_item,
                        status=(
                            StudentBatchPurchase
                            .Status.ACTIVE
                        ),
                        refunded_at=None,
                    )

                # --------------------------------------------------
                # EXISTING PURCHASE
                # --------------------------------------------------

                else:

                    # --------------------------------------------------
                    # NEVER REACTIVATE REFUNDED PURCHASE
                    # --------------------------------------------------

                    if (
                        purchase.status
                        == (
                            StudentBatchPurchase
                            .Status.REFUNDED
                        )
                    ):

                        messages.error(
                            request,
                            (
                                "A refunded batch purchase "
                                "cannot be reactivated."
                            ),
                        )

                        raise ValueError(
                            "Refunded batch purchase cannot be reactivated."
                        )

                    # --------------------------------------------------
                    # ACTIVE / REVOKED -> ACTIVE
                    # --------------------------------------------------

                    purchase.status = (
                        StudentBatchPurchase
                        .Status.ACTIVE
                    )

                    purchase.refunded_at = None

                    purchase.save(
                        update_fields=[
                            "status",
                            "refunded_at",
                        ]
                    )

            # --------------------------------------------------
            # ACCESS GRANTED TIMELINE
            # --------------------------------------------------

            create_order_timeline_event(
                order=order,
                payment=payment,
                event_type=(
                    OrderTimelineEvent
                    .EventType
                    .ACCESS_GRANTED
                ),
                title="Learning Access Granted",
                description=(
                    "Learning access was granted for the "
                    "batches included in the paid order."
                ),
                metadata={
                    "order_item_count": len(
                        order_items
                    ),
                    "payment_source": (
                        payment.payment_source
                    ),
                    "razorpay_payment_id": (
                        payment.razorpay_payment_id
                    ),
                },
            )

        # ------------------------------------------------------
        # SUCCESS MESSAGE
        # ------------------------------------------------------

        if is_real_razorpay_payment:

            messages.success(
                request,
                (
                    f"Real Razorpay payment for order "
                    f"{order.order_number} was preserved "
                    "and student access has been restored."
                ),
            )

        else:

            messages.success(
                request,
                (
                    f"Test payment scenario created for "
                    f"order {order.order_number}. "
                    "Order is now paid and student access "
                    "has been granted."
                ),
            )

    # ----------------------------------------------------------
    # ORDER NOT FOUND
    # ----------------------------------------------------------

    except Order.DoesNotExist:

        messages.error(
            request,
            "Order not found.",
        )

    # ----------------------------------------------------------
    # BUSINESS LOGIC ERROR
    # ----------------------------------------------------------

    except ValueError:

        # Detailed error message was already added.

        pass

    # ----------------------------------------------------------
    # UNEXPECTED ERROR
    # ----------------------------------------------------------

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            (
                "Unable to process the payment/access "
                "recovery action. Please try again."
            ),
        )

    # ------------------------------------------------------
    # RETURN
    # ------------------------------------------------------

    return redirect(
        "admin_order_detail",
        order_id=order_id,
    )

# ==========================================================
# REVERT PAYMENT / REMOVE ACCESS
# ==========================================================


@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_revert_payment_view(
    request,
    order_id,
):
    """
    Revert a paid order from Admin Order Management.

    Result:

        Order
            -> PAYMENT_FAILED

        Payment
            -> FAILED

        StudentBatchPurchase
            ACTIVE
            -> REVOKED

    Refund records are NOT modified.

    REFUNDED and PARTIALLY_REFUNDED orders are protected.

    The Order row is locked separately so PostgreSQL does
    not receive a FOR UPDATE lock across nullable joins.
    """

    # ------------------------------------------------------
    # LOCAL MODEL IMPORTS
    # ------------------------------------------------------

    from orders.models import (
        Order,
        Payment,
        StudentBatchPurchase,
        Invoice,
        OrderTimelineEvent,
    )

    try:

        with transaction.atomic():

            # --------------------------------------------------
            # LOCK ONLY THE ORDER ROW
            # --------------------------------------------------

            order = (
                Order.objects
                .select_for_update()
                .get(
                    pk=order_id,
                )
            )

            # --------------------------------------------------
            # REFUND SAFETY
            # --------------------------------------------------

            if order.status in {
                Order.Status.REFUNDED,
                Order.Status.PARTIALLY_REFUNDED,
            }:

                messages.error(
                    request,
                    (
                        "Refunded or partially refunded "
                        "orders cannot be reverted from "
                        "Order Management."
                    ),
                )

                return redirect(
                    "admin_order_detail",
                    order_id=order.id,
                )

            # --------------------------------------------------
            # ONLY PAID ORDERS CAN BE REVERTED
            # --------------------------------------------------

            if order.status != Order.Status.PAID:

                messages.error(
                    request,
                    "Only paid orders can be reverted.",
                )

                return redirect(
                    "admin_order_detail",
                    order_id=order.id,
                )

            # --------------------------------------------------
            # GET PAYMENT SEPARATELY
            # --------------------------------------------------

            payment = (
                Payment.objects
                .filter(
                    order=order,
                )
                .first()
            )

            # --------------------------------------------------
            # PAYMENT -> FAILED
            # --------------------------------------------------

            if payment is not None:

                payment.status = (
                    Payment.Status.FAILED
                )

                payment.failure_reason = (
                    "Payment reverted by admin."
                )

                payment.save(
                    update_fields=[
                        "status",
                        "failure_reason",
                        "updated_at",
                    ]
                )

                create_order_timeline_event(
                    order=order,
                    payment=payment,
                    event_type=(
                        OrderTimelineEvent.EventType.PAYMENT_FAILED
                    ),
                    title="Payment Failed",
                    description=(
                        "Payment was reverted by an administrator."
                    ),
                    metadata={
                        "reason": "Payment reverted by admin.",
                    },
                )

            # --------------------------------------------------
            # REMOVE INVOICE
            # --------------------------------------------------
            #
            # Invoice has no status field.
            #
            # Therefore a manually reverted payment should
            # not leave a successful invoice attached to an
            # order that is now PAYMENT_FAILED.
            #
            # If payment is marked received again later,
            # a fresh invoice will be created.
            # --------------------------------------------------

            Invoice.objects.filter(
                order=order,
            ).delete()

            # --------------------------------------------------
            # REVOKE ACTIVE STUDENT ACCESS
            # --------------------------------------------------

            revoked_access_count = (
                StudentBatchPurchase.objects.filter(
                    order=order,
                    student=order.user,
                    status=(
                        StudentBatchPurchase
                        .Status.ACTIVE
                    ),
                ).update(
                    status=(
                        StudentBatchPurchase
                        .Status.REVOKED
                    ),
                    refunded_at=None,
                )
            )

            if revoked_access_count > 0:
                create_order_timeline_event(
                    order=order,
                    payment=payment,
                    event_type=(
                        OrderTimelineEvent.EventType.ACCESS_REVOKED
                    ),
                    title="Learning Access Revoked",
                    description=(
                        "Learning access was revoked after "
                        "the payment was reverted."
                    ),
                    metadata={
                        "revoked_access_count": (
                            revoked_access_count
                        ),
                    },
                )

            # --------------------------------------------------
            # ORDER -> PAYMENT_FAILED
            # --------------------------------------------------

            order.status = (
                Order.Status.PAYMENT_FAILED
            )

            order.paid_at = None

            order.save(
                update_fields=[
                    "status",
                    "paid_at",
                    "updated_at",
                ]
            )

        # ------------------------------------------------------
        # SUCCESS
        # ------------------------------------------------------

        messages.success(
            request,
            (
                f"Payment for order "
                f"{order.order_number} "
                "was reverted, invoice removed, "
                "and student access was revoked."
            ),
        )

    # ----------------------------------------------------------
    # ORDER NOT FOUND
    # ----------------------------------------------------------

    except Order.DoesNotExist:

        messages.error(
            request,
            "Order not found.",
        )

    # ----------------------------------------------------------
    # UNEXPECTED ERROR
    # ----------------------------------------------------------

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            (
                "Unable to revert payment. "
                "Please try again."
            ),
        )

    # ------------------------------------------------------
    # RETURN
    # ------------------------------------------------------

    return redirect(
        "admin_order_detail",
        order_id=order_id,
    )


# ==========================================================
# ADMIN ORDER SELECTION
# ==========================================================


@login_required(login_url="admin_signin")
@admin_required
@require_POST
def admin_order_selection_view(request):
    """
    Save or remove Admin Order Management selections.

    Selection belongs to the logged-in admin and is stored
    through the AdminOrderSelection helper functions.
    """

    action = (
        request.POST
        .get(
            "action",
            "",
        )
        .strip()
        .lower()
    )

    order_id = (
        request.POST
        .get(
            "order_id",
            "",
        )
        .strip()
    )

    # ------------------------------------------------------
    # SELECT ONE ORDER
    # ------------------------------------------------------

    if action == "select":

        if not order_id:

            return JsonResponse(
                {
                    "success": False,
                    "message": "Order ID is required.",
                },
                status=400,
            )

        try:

            order_id = int(
                order_id
            )

        except (
            TypeError,
            ValueError,
        ):

            return JsonResponse(
                {
                    "success": False,
                    "message": "Invalid order ID.",
                },
                status=400,
            )

        success = save_admin_order_selection(
            request.user,
            order_id,
        )

        if not success:

            return JsonResponse(
                {
                    "success": False,
                    "message": (
                        "Unable to select this order."
                    ),
                },
                status=400,
            )

        return JsonResponse(
            {
                "success": True,
                "selected": True,
                "order_id": order_id,
            }
        )

    # ------------------------------------------------------
    # UNSELECT ONE ORDER
    # ------------------------------------------------------

    if action == "unselect":

        if not order_id:

            return JsonResponse(
                {
                    "success": False,
                    "message": "Order ID is required.",
                },
                status=400,
            )

        try:

            order_id = int(
                order_id
            )

        except (
            TypeError,
            ValueError,
        ):

            return JsonResponse(
                {
                    "success": False,
                    "message": "Invalid order ID.",
                },
                status=400,
            )

        remove_admin_order_selection(
            request.user,
            order_id,
        )

        return JsonResponse(
            {
                "success": True,
                "selected": False,
                "order_id": order_id,
            }
        )

    # ------------------------------------------------------
    # CLEAR ALL SELECTIONS
    # ------------------------------------------------------

    if action == "clear":

        clear_admin_order_selections(
            request.user,
        )

        return JsonResponse(
            {
                "success": True,
                "cleared": True,
            }
        )

    # ------------------------------------------------------
    # INVALID ACTION
    # ------------------------------------------------------

    return JsonResponse(
        {
            "success": False,
            "message": "Invalid selection action.",
        },
        status=400,
    )


# ==========================================================
# ADMIN INVOICE DETAIL
# ==========================================================


@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_invoice_detail_view(
    request,
    invoice_number,
):
    """
    Display one invoice for Admin Order Management.

    This is an admin-only invoice view.

    It is read-only.

    It does not modify:
        - Order
        - Payment
        - Student access
        - Refunds
    """

    from orders.models import Invoice

    try:

        invoice = (
            Invoice.objects
            .select_related(
                "order",
                "order__user",
                "order__payment",
            )
            .prefetch_related(
                "order__items__batch",
            )
            .get(
                invoice_number=invoice_number,
            )
        )

    except Invoice.DoesNotExist:

        messages.error(
            request,
            "Invoice not found.",
        )

        return redirect(
            "admin_orders"
        )

    return render(
        request,
        "admins/orders/invoice_detail.html",
        {
            "invoice": invoice,
        },
    )

# ==========================================================
# REFUND MANAGEMENT
# ==========================================================


# ==========================================================
# ADMIN REFUND LIST
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_refunds_view(request):
    """
    Display the Admin Refund Management listing.

    Refund parent statuses exposed by Admin:

        REQUESTED
        PROCESSING
        COMPLETED
        REJECTED

    Razorpay gateway failures are stored in RefundAttempt.
    They do not create a FAILED parent refund state.
    """

    context = get_admin_refund_listing_context(
        request
    )

    return render(
        request,
        "admins/refunds/refund_list.html",
        context,
    )


# ==========================================================
# ADMIN REFUND DETAIL
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_refund_detail_view(
    request,
    refund_id,
):
    """
    Display complete Admin Refund Details.

    Read-only page.

    Refund execution/rejection/reopening are handled
    by separate POST actions.
    """

    refund = get_admin_refund_detail(
        refund_id
    )

    refund.admin_type = get_admin_refund_type(
        refund
    )

    refund.admin_item_count = (
        get_admin_refund_item_count(
            refund
        )
    )

    refund.admin_amount = (
        get_admin_refund_amount(
            refund
        )
    )

    refund.admin_status_label = (
        refund.status.replace(
            "_",
            " ",
        ).title()
        if refund.status
        else ""
    )

    # ------------------------------------------------------
    # Latest gateway attempt
    # ------------------------------------------------------

    refund.admin_latest_attempt = (
        refund.attempts.first()
    )

    return render(
        request,
        "admins/refunds/refund_detail.html",
        {
            "refund": refund,
        },
    )


# ==========================================================
# ADMIN APPROVE / EXECUTE REFUND
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_approve_refund_view(
    request,
    refund_id,
):
    """
    Approve and execute a requested refund.

    The actual money movement is performed by Razorpay
    through execute_refund().

    Successful gateway result:

        Refund
            -> COMPLETED

        Student access
            -> removed for refunded items

        Order
            -> PARTIALLY_REFUNDED
               or
               REFUNDED

    Gateway failure:

        Refund
            -> REQUESTED

        RefundAttempt
            -> FAILED

        Student access
            -> unchanged

        Order
            -> unchanged
    """

    from orders.models import Refund

    refund = get_object_or_404(
        Refund,
        pk=refund_id,
    )

    # ------------------------------------------------------
    # Only REQUESTED refunds can be approved
    # ------------------------------------------------------

    if refund.status != Refund.Status.REQUESTED:

        messages.error(
            request,
            "This refund is not available for approval.",
        )

        return redirect(
            "admin_refund_detail",
            refund_id=refund.id,
        )

    try:

        execute_refund(
            refund.id
        )

        refund.refresh_from_db()

        # --------------------------------------------------
        # SUCCESS
        # --------------------------------------------------

        if refund.status == Refund.Status.COMPLETED:

            messages.success(
                request,
                (
                    f"Refund #{refund.id} was completed "
                    "successfully."
                ),
            )

        # --------------------------------------------------
        # GATEWAY FAILURE
        # --------------------------------------------------

        else:

            messages.warning(
                request,
                (
                    f"Refund #{refund.id} could not be "
                    "completed by Razorpay. The refund "
                    "remains requested and can be retried."
                ),
            )

    except ValueError as exc:

        messages.error(
            request,
            str(exc),
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            (
                "Unable to process this refund. "
                "No refund completion was recorded."
            ),
        )

    return redirect(
        "admin_refund_detail",
        refund_id=refund.id,
    )


# ==========================================================
# ADMIN RETRY REFUND
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_retry_refund_view(
    request,
    refund_id,
):
    """
    Retry a refund whose previous Razorpay attempt failed.

    The same Refund ID is reused.

    A new RefundAttempt is created by execute_refund().
    """

    from orders.models import Refund

    refund = get_object_or_404(
        Refund,
        pk=refund_id,
    )

    if refund.status != Refund.Status.REQUESTED:

        messages.error(
            request,
            (
                "Only a requested refund can be retried."
            ),
        )

        return redirect(
            "admin_refund_detail",
            refund_id=refund.id,
        )

    try:

        execute_refund(
            refund.id
        )

        refund.refresh_from_db()

        if refund.status == Refund.Status.COMPLETED:

            messages.success(
                request,
                (
                    f"Refund #{refund.id} was completed "
                    "successfully on retry."
                ),
            )

        else:

            messages.warning(
                request,
                (
                    f"Refund #{refund.id} is still requested "
                    "because the Razorpay refund attempt "
                    "did not complete."
                ),
            )

    except ValueError as exc:

        messages.error(
            request,
            str(exc),
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            (
                "Unable to retry this refund."
            ),
        )

    return redirect(
        "admin_refund_detail",
        refund_id=refund.id,
    )


# ==========================================================
# ADMIN REJECT REFUND
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_reject_refund_view(
    request,
    refund_id,
):
    """
    Reject a requested refund.

    A rejection reason is mandatory.

    Rejected refunds:

        Refund
            -> REJECTED

    No Razorpay refund is performed.

    Student access remains unchanged.
    """

    from orders.models import (
        Refund,
        OrderTimelineEvent,
    )

    refund = get_object_or_404(
        Refund,
        pk=refund_id,
    )

    # ------------------------------------------------------
    # Only REQUESTED refunds can be rejected
    # ------------------------------------------------------

    if refund.status != Refund.Status.REQUESTED:

        messages.error(
            request,
            (
                "Only a requested refund can be rejected."
            ),
        )

        return redirect(
            "admin_refund_detail",
            refund_id=refund.id,
        )

    rejection_reason = (
        request.POST.get(
            "rejection_reason",
            "",
        )
        .strip()
    )

    if not rejection_reason:

        messages.error(
            request,
            (
                "A rejection reason is required."
            ),
        )

        return redirect(
            "admin_refund_detail",
            refund_id=refund.id,
        )

    # ------------------------------------------------------
    # Save rejection
    # ------------------------------------------------------

    try:

        with transaction.atomic():

            locked_refund = (
                Refund.objects
                .select_for_update()
                .get(
                    pk=refund.id,
                )
            )

            # Re-check after acquiring lock

            if (
                locked_refund.status
                != Refund.Status.REQUESTED
            ):

                messages.error(
                    request,
                    (
                        "This refund is no longer "
                        "available for rejection."
                    ),
                )

                return redirect(
                    "admin_refund_detail",
                    refund_id=locked_refund.id,
                )

            locked_refund.status = (
                Refund.Status.REJECTED
            )

            locked_refund.admin_note = (
                rejection_reason
            )

            locked_refund.processed_at = (
                timezone.now()
            )

            locked_refund.save(
                update_fields=[
                    "status",
                    "admin_note",
                    "processed_at",
                ]
            )

            create_order_timeline_event(
                order=locked_refund.order,
                refund=locked_refund,
                event_type=(
                    OrderTimelineEvent.EventType.REFUND_REJECTED
                ),
                title="Refund Rejected",
                description=(
                    "The refund request was rejected by "
                    "an administrator."
                ),
                metadata={
                    "rejection_reason": rejection_reason,
                },
            )

        messages.warning(
            request,
            (
                f"Refund #{ refund.refund_request_id } was rejected."
            ),
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            (
                "Unable to reject this refund."
            ),
        )

    return redirect(
        "admin_refund_detail",
        refund_id=refund.id,
    )


# ==========================================================
# ADMIN REOPEN REJECTED REFUND
# ==========================================================

@login_required(login_url="admin_signin")
@admin_required
@require_POST
@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
def admin_reopen_refund_view(
    request,
    refund_id,
):
    """
    Reopen a rejected refund.

    IMPORTANT:

        Reopening keeps the SAME Refund ID.

        It does not create a new Refund.

    A new Refund ID is created only when the student/admin
    creates a genuinely new refund request.
    """

    from orders.models import (
        Refund,
        OrderTimelineEvent,
    )

    try:

        with transaction.atomic():

            refund = (
                Refund.objects
                .select_for_update()
                .get(
                    pk=refund_id,
                )
            )

            # --------------------------------------------------
            # Only rejected refunds can be reopened
            # --------------------------------------------------

            if (
                refund.status
                != Refund.Status.REJECTED
            ):

                messages.error(
                    request,
                    (
                        "Only a rejected refund can be reopened."
                    ),
                )

                return redirect(
                    "admin_refund_detail",
                    refund_id=refund.id,
                )

            # --------------------------------------------------
            # Reopen
            # --------------------------------------------------

            refund.status = (
                Refund.Status.REQUESTED
            )

            refund.processed_at = None

            refund.save(
                update_fields=[
                    "status",
                    "processed_at",
                ]
            )

            create_order_timeline_event(
                order=refund.order,
                refund=refund,
                event_type=(
                    OrderTimelineEvent.EventType.REFUND_REOPENED
                ),
                title="Refund Reopened",
                description=(
                    "The previously rejected refund request "
                    "was reopened for review."
                ),
            )

        messages.success(
            request,
            (
                f"Refund #{refund.id} was reopened "
                "successfully."
            ),
        )

    except Refund.DoesNotExist:

        messages.error(
            request,
            "Refund not found.",
        )

        return redirect(
            "admin_refunds"
        )

    except Exception:

        import traceback

        traceback.print_exc()

        messages.error(
            request,
            (
                "Unable to reopen this refund."
            ),
        )

    return redirect(
        "admin_refund_detail",
        refund_id=refund.id,
    )

# ==========================================================
# ADMIN COURSE BUILDER ENTRY POINT
# ==========================================================

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def admin_course_builder_entry_view(request, batch_id, subject_id):

    # ------------------------------------------------------
    # Validate selected batch
    # ------------------------------------------------------

    batch = get_object_or_404(
        Batch,
        id=batch_id,
    )

    # ------------------------------------------------------
    # Validate that the subject belongs to this batch
    # ------------------------------------------------------

    subject = get_object_or_404(
        Subject,
        id=subject_id,
        batch=batch,
    )

    # ------------------------------------------------------
    # Redirect to the shared Course Builder
    # ------------------------------------------------------

    return redirect(
        "courses:course_builder",
        batch_id=batch.id,
        subject_id=subject.id,
    )




# ============================================================
# ADMIN FAQ / HELP VIDEO MANAGEMENT
# ============================================================

import logging
from pathlib import Path

from cloudinary.exceptions import Error as CloudinaryError

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_POST


FAQ_VIDEO_MAX_TITLE_LENGTH = 200
FAQ_VIDEO_MAX_DESCRIPTION_LENGTH = 250
FAQ_VIDEO_MAX_FILE_SIZE = 500 * 1024 * 1024

FAQ_VIDEO_ALLOWED_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".webm",
}

FAQ_VIDEO_ALLOWED_MIME_TYPES = {
    "video/mp4",
    "video/quicktime",
    "video/x-m4v",
    "video/webm",
    "application/octet-stream",
}


# ============================================================
# FORM HELPERS
# ============================================================

def _faq_video_form_context(
    video=None,
    form_data=None,
    page_heading="Add Help Video",
    form_errors=None,
):
    return {
        "video": video,
        "form_data": form_data or {},
        "form_errors": form_errors or [],
        "category_choices": FAQVideo.CATEGORY_CHOICES,
        "audience_choices": FAQVideo.AUDIENCE_CHOICES,
        "status_choices": FAQVideo.STATUS_CHOICES,
        "page_heading": page_heading,
        "max_description_length": FAQ_VIDEO_MAX_DESCRIPTION_LENGTH,
        "max_video_size_mb": 500,
    }


def _faq_video_render_form(
    request,
    video=None,
    page_heading="Add Help Video",
    form_data=None,
    form_errors=None,
):
    return render(
        request,
        "admins/faq_videos/faq_video_form.html",
        _faq_video_form_context(
            video=video,
            form_data=form_data,
            page_heading=page_heading,
            form_errors=form_errors,
        ),
    )


def _faq_video_file_error(uploaded_file):
    """Validate an uploaded file before sending it to Cloudinary."""

    if not uploaded_file:
        return None

    extension = Path(uploaded_file.name).suffix.lower()

    if extension not in FAQ_VIDEO_ALLOWED_EXTENSIONS:
        return (
            "Unsupported video format. Only MP4, MOV, M4V "
            "and WEBM files are allowed."
        )

    if uploaded_file.size == 0:
        return "The uploaded video file is empty."

    if uploaded_file.size > FAQ_VIDEO_MAX_FILE_SIZE:
        return "Video size cannot exceed 500 MB."

    content_type = (
        getattr(uploaded_file, "content_type", "") or ""
    ).lower().strip()

    if (
        content_type
        and content_type not in FAQ_VIDEO_ALLOWED_MIME_TYPES
    ):
        return (
            "Invalid video content type. Please upload an MP4, "
            "MOV, M4V or WEBM video."
        )

    return None


def _faq_video_validate_fields(
    title,
    description,
    category,
    audience,
    status,
    uploaded_file=None,
    video_url="",
    editing=False,
    existing_video=None,
):
    """Validate every submitted field before saving or uploading."""

    errors = []

    # Title
    if not title:
        errors.append("Video title is required.")
    elif len(title) > FAQ_VIDEO_MAX_TITLE_LENGTH:
        errors.append("Video title cannot exceed 200 characters.")

    # Description
    if len(description) > FAQ_VIDEO_MAX_DESCRIPTION_LENGTH:
        errors.append("Description cannot exceed 250 characters.")

    # Category
    valid_categories = dict(FAQVideo.CATEGORY_CHOICES)

    if not category:
        errors.append("Please select a category.")
    elif category not in valid_categories:
        errors.append("Select a valid category.")

    # Audience
    valid_audiences = dict(FAQVideo.AUDIENCE_CHOICES)

    if not audience:
        errors.append("Please select an audience.")
    elif audience not in valid_audiences:
        errors.append("Select a valid audience.")

    # Status
    valid_statuses = dict(FAQVideo.STATUS_CHOICES)

    if not status:
        errors.append("Please select a status.")
    elif status not in valid_statuses:
        errors.append("Select a valid status.")

    # When editing an existing external URL, distinguish an unchanged
    # URL from a newly submitted replacement URL.
    effective_url = video_url

    if (
        editing
        and existing_video
        and uploaded_file
        and video_url == (existing_video.video_url or "")
    ):
        effective_url = ""

    # Uploaded file
    if uploaded_file:
        file_error = _faq_video_file_error(uploaded_file)

        if file_error:
            errors.append(file_error)

    # Source conflict
    if uploaded_file and effective_url:
        errors.append(
            "Provide either an uploaded video or a video URL, not both."
        )

    # URL
    if effective_url:
        try:
            URLValidator(schemes=["http", "https"])(effective_url)
        except ValidationError:
            errors.append(
                "Enter a valid HTTP or HTTPS video URL."
            )

    # Require a source when creating a new record.
    if not editing and not uploaded_file and not effective_url:
        errors.append(
            "Please upload a video or enter an external video URL."
        )

    # If editing a record that has no existing source, require a new one.
    if (
        editing
        and existing_video
        and not uploaded_file
        and not effective_url
        and not existing_video.video_file
        and not existing_video.video_url
    ):
        errors.append(
            "Please upload a video or enter an external video URL."
        )

    return errors, effective_url


def _faq_video_save(video):
    """
    Validate and save the FAQ video.

    Return an empty list on success or user-displayable errors
    on validation or Cloudinary upload failure.
    """

    try:
        video.full_clean()
        video.save()
        return []

    except ValidationError as exc:
        return list(exc.messages)

    except CloudinaryError:
        logging.getLogger(__name__).exception(
            "Cloudinary upload failed for FAQVideo %s",
            video.pk or "new",
        )
        return [
            "The video could not be uploaded to Cloudinary. "
            "Check the video format and file size, then try again."
        ]


# ============================================================
# LIST / FILTER FAQ VIDEOS
# ============================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
def admin_faq_videos_view(request):
    """List and filter FAQ/help videos."""

    videos = FAQVideo.objects.select_related("created_by").all()

    search = request.GET.get("search", "").strip()
    category = request.GET.get("category", "").strip()
    audience = request.GET.get("audience", "").strip()
    status = request.GET.get("status", "").strip()

    if search:
        videos = videos.filter(
            Q(title__icontains=search)
            | Q(description__icontains=search)
        )

    valid_categories = {
        value for value, label in FAQVideo.CATEGORY_CHOICES
    }
    valid_audiences = {
        value for value, label in FAQVideo.AUDIENCE_CHOICES
    }
    valid_statuses = {
        value for value, label in FAQVideo.STATUS_CHOICES
    }

    if category in valid_categories:
        videos = videos.filter(category=category)
    else:
        category = ""

    if audience in valid_audiences:
        videos = videos.filter(audience=audience)
    else:
        audience = ""

    if status in valid_statuses:
        videos = videos.filter(status=status)
    else:
        status = ""

    return render(
        request,
        "admins/faq_videos/faq_video_list.html",
        {
            "videos": videos,
            "search": search,
            "selected_category": category,
            "selected_audience": audience,
            "selected_status": status,
            "category_choices": FAQVideo.CATEGORY_CHOICES,
            "audience_choices": FAQVideo.AUDIENCE_CHOICES,
            "status_choices": FAQVideo.STATUS_CHOICES,
        },
    )


# ============================================================
# CREATE FAQ VIDEO
# ============================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
def admin_faq_video_create_view(request):
    """Create a help video with server-side validation."""

    if request.method != "POST":
        return _faq_video_render_form(
            request,
            page_heading="Add Help Video",
        )

    title = request.POST.get("title", "").strip()
    description = request.POST.get("description", "").strip()
    category = request.POST.get("category", "").strip()
    audience = request.POST.get("audience", "").strip()
    status = request.POST.get("status", "").strip()

    video_file = request.FILES.get("video_file")
    video_url = request.POST.get("video_url", "").strip()

    errors, effective_url = _faq_video_validate_fields(
        title=title,
        description=description,
        category=category,
        audience=audience,
        status=status,
        uploaded_file=video_file,
        video_url=video_url,
    )

    if errors:
        return _faq_video_render_form(
            request,
            form_data=request.POST,
            form_errors=errors,
            page_heading="Add Help Video",
        )

    video = FAQVideo(
        title=title,
        description=description,
        category=category,
        audience=audience,
        status=status,
        video_file=video_file,
        video_url=effective_url,
        created_by=request.user,
    )

    errors = _faq_video_save(video)

    if errors:
        return _faq_video_render_form(
            request,
            form_data=request.POST,
            form_errors=errors,
            page_heading="Add Help Video",
        )

    messages.success(
        request,
        "Help video created successfully.",
    )

    return redirect("admin_faq_videos")


# ============================================================
# EDIT FAQ VIDEO
# ============================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
def admin_faq_video_edit_view(request, video_id):
    """Edit an existing FAQ/help video."""

    video = get_object_or_404(FAQVideo, pk=video_id)

    if request.method != "POST":
        return _faq_video_render_form(
            request,
            video=video,
            page_heading="Edit Help Video",
        )

    title = request.POST.get("title", "").strip()
    description = request.POST.get("description", "").strip()
    category = request.POST.get("category", "").strip()
    audience = request.POST.get("audience", "").strip()
    status = request.POST.get("status", "").strip()

    new_video_file = request.FILES.get("video_file")
    submitted_url = request.POST.get("video_url", "").strip()

    errors, effective_url = _faq_video_validate_fields(
        title=title,
        description=description,
        category=category,
        audience=audience,
        status=status,
        uploaded_file=new_video_file,
        video_url=submitted_url,
        editing=True,
        existing_video=video,
    )

    if errors:
        return _faq_video_render_form(
            request,
            video=video,
            form_data=request.POST,
            form_errors=errors,
            page_heading="Edit Help Video",
        )

    # Replace the source only when a new source is supplied.
    if new_video_file:
        video.video_file = new_video_file
        video.video_url = ""

    elif effective_url and effective_url != (video.video_url or ""):
        video.video_file = None
        video.video_url = effective_url

    video.title = title
    video.description = description
    video.category = category
    video.audience = audience
    video.status = status

    errors = _faq_video_save(video)

    if errors:
        # Restore the persisted record if replacement upload fails.
        video.refresh_from_db()

        return _faq_video_render_form(
            request,
            video=video,
            form_data=request.POST,
            form_errors=errors,
            page_heading="Edit Help Video",
        )

    messages.success(
        request,
        "Help video updated successfully.",
    )

    return redirect("admin_faq_videos")


# ============================================================
# PUBLISH / MOVE TO DRAFT
# ============================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
@require_POST
def admin_faq_video_toggle_view(request, video_id):
    """Publish a video or move it back to draft."""

    video = get_object_or_404(FAQVideo, pk=video_id)

    if video.status == "published":
        video.status = "draft"
        video.save(update_fields=["status", "updated_at"])

        messages.success(
            request,
            "Help video moved to Draft.",
        )

        return redirect("admin_faq_videos")

    video.status = "published"

    try:
        video.full_clean()
        video.save(update_fields=["status", "updated_at"])

    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)

        return redirect("admin_faq_videos")

    messages.success(
        request,
        "Help video published successfully.",
    )

    return redirect("admin_faq_videos")


# ============================================================
# DELETE FAQ VIDEO
# ============================================================

@cache_control(
    no_cache=True,
    must_revalidate=True,
    no_store=True,
)
@admin_required
@require_POST
def admin_faq_video_delete_view(request, video_id):
    """Delete the FAQ video and attempt Cloudinary cleanup."""

    video = get_object_or_404(FAQVideo, pk=video_id)
    title = video.title

    if video.video_file:
        public_id = getattr(video.video_file, "public_id", None)

        if public_id:
            try:
                from cloudinary.uploader import destroy

                destroy(
                    public_id,
                    resource_type="video",
                    invalidate=True,
                )

            except Exception:
                logging.getLogger(__name__).exception(
                    "Cloudinary cleanup failed for FAQVideo %s",
                    video.pk,
                )

    video.delete()

    messages.success(
        request,
        f"Help video '{title}' deleted successfully.",
    )

    return redirect("admin_faq_videos")


# ==========================================================
# ADMIN ANALYTICS
# ==========================================================

@cache_control(no_cache=True, must_revalidate=True, no_store=True)
@admin_required
def admin_analytics_view(request):
    today = timezone.localdate()
    range_key = request.GET.get("range", "30d")
    batch_id = request.GET.get("batch", "").strip()

    # ------------------------------------------------------
    # DATE RANGE
    # ------------------------------------------------------
    if range_key == "7d":
        start_date = today - timedelta(days=6)
        end_date = today
    elif range_key == "month":
        start_date = today.replace(day=1)
        end_date = today
    elif range_key == "3m":
        start_date = today - timedelta(days=89)
        end_date = today
    elif range_key == "year":
        start_date = today.replace(month=1, day=1)
        end_date = today
    elif range_key == "custom":
        try:
            start_date = date.fromisoformat(request.GET.get("start", ""))
        except (TypeError, ValueError):
            start_date = today - timedelta(days=29)

        try:
            end_date = date.fromisoformat(request.GET.get("end", ""))
        except (TypeError, ValueError):
            end_date = today

        if start_date > end_date:
            start_date, end_date = end_date, start_date

        # Do not include future dates in the reporting period.
        end_date = min(end_date, today)
        start_date = min(start_date, end_date)
    else:
        range_key = "30d"
        start_date = today - timedelta(days=29)
        end_date = today

    start_dt = timezone.make_aware(
        datetime.combine(start_date, datetime.min.time())
    )
    end_dt = timezone.make_aware(
        datetime.combine(end_date + timedelta(days=1), datetime.min.time())
    )

    # ------------------------------------------------------
    # BATCH FILTER
    # ------------------------------------------------------
    batches = Batch.objects.order_by("batch_name")
    selected_batch = None

    if batch_id.isdigit():
        selected_batch = batches.filter(pk=int(batch_id)).first()

    if selected_batch is None:
        batch_id = ""

    # ------------------------------------------------------
    # STUDENTS AND REGISTRATIONS
    # ------------------------------------------------------
    students = User.objects.filter(
        is_staff=False,
        is_superuser=False,
        teacher_profile__isnull=True,
    )

    student_profiles = StudentProfile.objects.filter(
        user__in=students,
        joined_at__gte=start_dt,
        joined_at__lt=end_dt,
    )

    total_students = students.count()
    active_students = students.filter(is_active=True).count()
    registrations_period = student_profiles.count()

    registration_rows = (
        student_profiles.annotate(day=TruncDate("joined_at"))
        .values("day")
        .annotate(total=Count("id"))
        .order_by("day")
    )
    registrations_by_day = {
        row["day"]: row["total"]
        for row in registration_rows
        if row["day"] is not None
    }

    # ------------------------------------------------------
    # TEACHERS, BATCHES, SUBJECTS AND ASSIGNMENTS
    # ------------------------------------------------------
    total_teachers = Teacher.objects.count()
    active_teachers = Teacher.objects.filter(is_blocked=False).count()
    total_batches = Batch.objects.count()
    published_batches = Batch.objects.filter(batch_status="published").count()
    total_subjects = Subject.objects.count()
    published_subjects = Subject.objects.filter(subject_status="published").count()
    active_assignments = TeacherBatch.objects.filter(is_active=True).count()

    # ------------------------------------------------------
    # ORDERS, CAPTURED PAYMENTS AND COMPLETED REFUNDS
    # ------------------------------------------------------
    period_orders = Order.objects.filter(
        created_at__gte=start_dt,
        created_at__lt=end_dt,
    )
    if selected_batch:
        period_orders = period_orders.filter(
            items__batch=selected_batch
        ).distinct()
    order_count = period_orders.count()

    captured_payments = Payment.objects.filter(
        status="captured",
        captured_at__gte=start_dt,
        captured_at__lt=end_dt,
        order__status__in=["paid", "partially_refunded", "refunded"],
    )
    if selected_batch:
        captured_payments = captured_payments.filter(
            order__items__batch=selected_batch
        ).distinct()

    revenue_total = (
        captured_payments.aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    refunds_qs = Refund.objects.filter(
        status="completed",
        processed_at__gte=start_dt,
        processed_at__lt=end_dt,
    )
    if selected_batch:
        refunds_qs = refunds_qs.filter(
            order__items__batch=selected_batch
        ).distinct()

    # Count completed refund records once; do not sum refund-item rows.
    refund_total = (
        refunds_qs.aggregate(total=Sum("refunded_amount"))["total"]
        or Decimal("0.00")
    )
    net_revenue = revenue_total - refund_total

    # ------------------------------------------------------
    # BATCH PURCHASES / ENROLLMENTS
    # ------------------------------------------------------
    period_purchases = StudentBatchPurchase.objects.filter(
        purchased_at__gte=start_dt,
        purchased_at__lt=end_dt,
    )
    if selected_batch:
        period_purchases = period_purchases.filter(batch=selected_batch)
    enrollment_count = period_purchases.count()

    top_batches_qs = StudentBatchPurchase.objects.filter(
        status="active",
        purchased_at__gte=start_dt,
        purchased_at__lt=end_dt,
    )
    if selected_batch:
        top_batches_qs = top_batches_qs.filter(batch=selected_batch)

    top_batch_rows = (
        top_batches_qs.values(
            "batch_id", "batch__batch_name", "batch__batch_status"
        )
        .annotate(students=Count("student_id", distinct=True))
        .order_by("-students", "batch__batch_name")[:5]
    )
    top_batches = [
        {
            "name": row["batch__batch_name"],
            "students": row["students"],
            "status": row["batch__batch_status"],
        }
        for row in top_batch_rows
    ]

    # ------------------------------------------------------
    # DAILY CHART DATA
    # ------------------------------------------------------
    daily_payment_rows = (
        captured_payments.annotate(day=TruncDate("captured_at"))
        .values("day")
        .annotate(total=Sum("amount"))
        .order_by("day")
    )
    revenue_by_day = {
        row["day"]: row["total"] or Decimal("0.00")
        for row in daily_payment_rows
        if row["day"] is not None
    }

    daily_refund_rows = (
        refunds_qs.annotate(day=TruncDate("processed_at"))
        .values("day")
        .annotate(total=Sum("refunded_amount"))
        .order_by("day")
    )
    refunds_by_day = {
        row["day"]: row["total"] or Decimal("0.00")
        for row in daily_refund_rows
        if row["day"] is not None
    }

    # Display at most 31 daily columns, even for a longer date range.
    chart_start = max(start_date, end_date - timedelta(days=30))
    chart_dates = []
    current_day = chart_start
    while current_day <= end_date:
        chart_dates.append(current_day)
        current_day += timedelta(days=1)

    max_money = max(
        [float(revenue_by_day.get(day, 0)) for day in chart_dates]
        + [float(refunds_by_day.get(day, 0)) for day in chart_dates]
        + [1.0]
    )
    max_students = max(
        [registrations_by_day.get(day, 0) for day in chart_dates] + [1]
    )

    chart_rows = []
    for day in chart_dates:
        sales = revenue_by_day.get(day, Decimal("0.00"))
        refunds = refunds_by_day.get(day, Decimal("0.00"))
        registrations = registrations_by_day.get(day, 0)

        chart_rows.append({
            "date": day,
            "label": day.strftime("%d %b"),
            "sales": sales,
            "refunds": refunds,
            "sales_height": max(3, min(100, float(sales) / max_money * 100)),
            "refund_height": max(3, min(100, float(refunds) / max_money * 100)),
            "registrations": registrations,
            "student_height": max(
                3, min(100, registrations / max_students * 100)
            ),
        })

    # ------------------------------------------------------
    # TOP SUBJECTS BY ACTIVE TEACHER ASSIGNMENTS
    # This is assignment activity, not student subject enrolment.
    # ------------------------------------------------------
    subject_qs = Subject.objects.all()
    if selected_batch:
        subject_qs = subject_qs.filter(batch=selected_batch)

    top_subjects = list(
        subject_qs.annotate(
            teacher_count=Count(
                "assigned_teachers",
                filter=Q(assigned_teachers__is_active=True),
                distinct=True,
            )
        ).order_by("-teacher_count", "subject_name")[:5]
    )

    # ------------------------------------------------------
    # TOP TEACHERS BY ACTIVE ASSIGNMENTS
    # ------------------------------------------------------
    teacher_rows = Teacher.objects.annotate(
        subject_assignments=Count(
            "assigned_subjects",
            filter=Q(assigned_subjects__is_active=True),
            distinct=True,
        ),
        batch_assignments=Count(
            "assigned_batches",
            filter=Q(assigned_batches__is_active=True),
            distinct=True,
        ),
    ).order_by(
        "-subject_assignments", "-batch_assignments", "full_name"
    )[:5]

    top_teachers = [
        {
            "name": teacher.full_name,
            "subjects": teacher.subject_assignments,
            "batches": teacher.batch_assignments,
            "blocked": teacher.is_blocked,
        }
        for teacher in teacher_rows
    ]

    # ------------------------------------------------------
    # RECENT ORDERS
    # ------------------------------------------------------
    recent_orders_qs = (
        Order.objects.select_related("user")
        .prefetch_related("items")
        .order_by("-created_at")
    )
    if selected_batch:
        recent_orders_qs = recent_orders_qs.filter(
            items__batch=selected_batch
        ).distinct()

    recent_orders = []
    for order in recent_orders_qs[:5]:
        item_names = list(
            order.items.values_list("batch_name", flat=True)[:2]
        )
        recent_orders.append({
            "number": order.order_number,
            "student": order.full_name or order.user.get_username(),
            "batch": ", ".join(item_names) or "—",
            "amount": order.final_amount,
            "date": order.created_at,
            "status": order.status,
            "currency": order.currency or "INR",
        })

    # ------------------------------------------------------
    # RECENT REFUNDS
    # ------------------------------------------------------
    recent_refunds_qs = (
        Refund.objects.select_related("student", "order")
        .order_by("-requested_at")
    )
    if selected_batch:
        recent_refunds_qs = recent_refunds_qs.filter(
            order__items__batch=selected_batch
        ).distinct()

    recent_refunds = [
        {
            "student": refund.student.get_username(),
            "number": refund.refund_request_id or f"Refund #{refund.pk}",
            "amount": (
                refund.refunded_amount
                if refund.status == "completed"
                else refund.requested_amount
            ),
            "date": refund.processed_at or refund.requested_at,
            "status": refund.status,
        }
        for refund in recent_refunds_qs[:5]
    ]

    # ------------------------------------------------------
    # COUPON USAGE FROM HISTORICAL ORDER COUPON SNAPSHOTS
    # ------------------------------------------------------
    coupon_rows = OrderCoupon.objects.filter(
        order__created_at__gte=start_dt,
        order__created_at__lt=end_dt,
    )
    if selected_batch:
        coupon_rows = coupon_rows.filter(
            Q(applied_batch=selected_batch)
            | Q(order__items__batch=selected_batch)
        ).distinct()

    top_coupons = list(
        coupon_rows.values("coupon_code")
        .annotate(uses=Count("id"), discount=Sum("discount_amount"))
        .order_by("-uses", "-discount")[:5]
    )
    coupons_used = coupon_rows.count()
    coupon_discount_total = (
        coupon_rows.aggregate(total=Sum("discount_amount"))["total"]
        or Decimal("0.00")
    )

    # ------------------------------------------------------
    # PREVIOUS PERIOD REVENUE COMPARISON
    # ------------------------------------------------------
    period_days = max(1, (end_date - start_date).days + 1)
    previous_start = start_date - timedelta(days=period_days)
    previous_start_dt = timezone.make_aware(
        datetime.combine(previous_start, datetime.min.time())
    )

    previous_payments = Payment.objects.filter(
        status="captured",
        captured_at__gte=previous_start_dt,
        captured_at__lt=start_dt,
        order__status__in=["paid", "partially_refunded", "refunded"],
    )
    if selected_batch:
        previous_payments = previous_payments.filter(
            order__items__batch=selected_batch
        ).distinct()

    previous_revenue = (
        previous_payments.aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    revenue_change = None
    if previous_revenue:
        revenue_change = round(
            float((revenue_total - previous_revenue) / previous_revenue * 100),
            1,
        )

    # ------------------------------------------------------
    # TEMPLATE CONTEXT
    # ------------------------------------------------------
    context = {
        "today": today,
        "start_date": start_date,
        "end_date": end_date,
        "range_key": range_key,
        "batch_id": batch_id,
        "batches": batches,
        "selected_batch": selected_batch,
        "total_students": total_students,
        "active_students": active_students,
        "total_teachers": total_teachers,
        "active_teachers": active_teachers,
        "total_batches": total_batches,
        "published_batches": published_batches,
        "total_subjects": total_subjects,
        "published_subjects": published_subjects,
        "active_assignments": active_assignments,
        "revenue_total": revenue_total,
        "refund_total": refund_total,
        "net_revenue": net_revenue,
        "order_count": order_count,
        "enrollment_count": enrollment_count,
        "registrations_period": registrations_period,
        "coupon_discount_total": coupon_discount_total,
        "coupons_used": coupons_used,
        "revenue_change": revenue_change,
        "chart_rows": chart_rows,
        "max_money": max_money,
        "max_students": max_students,
        "top_batches": top_batches,
        "top_subjects": top_subjects,
        "top_teachers": top_teachers,
        "recent_orders": recent_orders,
        "recent_refunds": recent_refunds,
        "top_coupons": top_coupons,
    }

    return render(request, "admins/analytics/analytics.html", context)