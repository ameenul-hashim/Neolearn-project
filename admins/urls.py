from django.urls import path





from .views import (

    # ==========================================================

    # AUTH

    # ==========================================================

    admin_signin_view,

    admin_dashboard_view,

    admin_logout_view,

    admin_settings_view,



    # ==========================================================

    # STUDENTS

    # ==========================================================

    admin_students_view,

    edit_student_view,

    block_student_view,

    unblock_student_view,

    delete_student_view,







    # ==========================================================

    # BATCHES

    # ==========================================================

    admin_batches_view,

    create_batch_view,

    edit_batch_view,

    delete_batch_view,

    batch_subjects,

    batch_timeline_view,
    
    batch_student_management_view,




    # ==========================================================

    # SUBJECTS

    # ==========================================================

    admin_subjects_view,

    create_subject_view,

    edit_subject_view,

    delete_subject_view,





    # ==========================================================

    # TEACHERS

    # ==========================================================

    admin_teachers,

    create_teacher_view,

    admin_assign_teacher_batch,

    admin_teacher_assignments,

    admin_view_teacher_subjects,

    admin_remove_teacher_batch,

    admin_remove_teacher_subject,

    admin_block_teacher,

    admin_unblock_teacher,

    admin_delete_teacher,

    get_teacher_batches_data,

    admin_teacher_detail_view,

    admin_edit_teacher_view,





    # ==========================================================

    # COUPONS

    # ==========================================================

    admin_coupons_view,

    create_coupon_view,

    edit_coupon_view,

    toggle_coupon_status_view,

    delete_coupon_view,





    # ==========================================================

    # ORDER MANAGEMENT

    # ==========================================================

    admin_orders_view,

    admin_order_detail_view,

    admin_order_selection_view,

    admin_create_test_payment_scenario_view,

    admin_revert_payment_view,

    admin_invoice_detail_view,





    # ==========================================================

    # REFUND MANAGEMENT

    # ==========================================================

    admin_refunds_view,

    admin_refund_detail_view,

    admin_approve_refund_view,

    admin_retry_refund_view,

    admin_reject_refund_view,

    admin_reopen_refund_view,





    # ==========================================================

    # ADMIN COURSE BUILDER

    # ==========================================================

    admin_course_builder_entry_view,



    #---------------------------------------------------------

    # FAQ / HELP VIDEOS

    #---------------------------------------------------------



    admin_faq_videos_view,

    admin_faq_video_create_view,

    admin_faq_video_edit_view,

    admin_faq_video_toggle_view,

    admin_faq_video_delete_view,



    #---------------------------------------------------------

    # ANALYTICS

    #---------------------------------------------------------

    admin_analytics_view,



)





urlpatterns = [



    # ==========================================================

    # AUTH

    # ==========================================================



    path(

        "signin/",

        admin_signin_view,

        name="admin_signin",

    ),



    path(

        "dashboard/",

        admin_dashboard_view,

        name="admin_dashboard",

    ),



    path(

        "logout/",

        admin_logout_view,

        name="admin_logout",

    ),





    # ==========================================================

    # ADMIN SETTINGS

    # ==========================================================



    path(

        "settings/",

        admin_settings_view,

        name="admin_settings",

    ),



    # ==========================================================

    # STUDENTS

    # ==========================================================



    path(

        "students/",

        admin_students_view,

        name="admin_students",

    ),



    path(

        "students/<int:user_id>/edit/",

        edit_student_view,

        name="edit_student",

    ),



    path(

        "students/block/<int:user_id>/",

        block_student_view,

        name="block_student",

    ),



    path(

        "students/unblock/<int:user_id>/",

        unblock_student_view,

        name="unblock_student",

    ),



    path(

        "students/delete/<int:user_id>/",

        delete_student_view,

        name="delete_student",

    ),





    # ==========================================================

    # BATCHES

    # ==========================================================



    path(

        "batches/",

        admin_batches_view,

        name="admin_batches",

    ),



    path(

        "batches/create/",

        create_batch_view,

        name="create_batch",

    ),



    path(

        "edit-batch/<int:batch_id>/",

        edit_batch_view,

        name="edit_batch",

    ),



    path(

        "batches/delete/<int:batch_id>/",

        delete_batch_view,

        name="delete_batch",

    ),



    path(

        "batches/<int:batch_id>/subjects/",

        batch_subjects,

        name="batch_subjects",

    ),

    path(
        "batches/<int:batch_id>/timeline/",
        batch_timeline_view,
        name="batch_timeline",
    ),

    path(
    "batches/<int:batch_id>/students/",
    batch_student_management_view,
    name="batch_student_management",
    ),

    # ==========================================================

    # SUBJECTS

    # ==========================================================



    path(

        "subjects/",

        admin_subjects_view,

        name="admin_subjects",

    ),



    path(

        "subjects/create/",

        create_subject_view,

        name="create_subject",

    ),



    path(

        "subjects/edit/<int:subject_id>/",

        edit_subject_view,

        name="edit_subject",

    ),



    path(

        "subjects/delete/<int:subject_id>/",

        delete_subject_view,

        name="delete_subject",

    ),





    # ==========================================================

    # TEACHERS

    # ==========================================================



    path(

        "teachers/",

        admin_teachers,

        name="admin_teachers",

    ),



    path(

        "teachers/create/",

        create_teacher_view,

        name="create_teacher",

    ),



    path(

        "teachers/<int:teacher_id>/assign-batch/",

        admin_assign_teacher_batch,

        name="admin_assign_teacher_batch",

    ),



    path(

        "teachers/<int:teacher_id>/assignments/",

        admin_teacher_assignments,

        name="admin_teacher_assignments",

    ),



    path(

        "teachers/<int:teacher_id>/batch/<int:batch_id>/subjects/",

        admin_view_teacher_subjects,

        name="admin_view_teacher_subjects",

    ),



    path(

        "teacher-batch/<int:assignment_id>/remove/",

        admin_remove_teacher_batch,

        name="admin_remove_teacher_batch",

    ),



    path(

        "teacher-subject/<int:assignment_id>/remove/",

        admin_remove_teacher_subject,

        name="admin_remove_teacher_subject",

    ),



    path(

        "teachers/<int:teacher_id>/block/",

        admin_block_teacher,

        name="admin_block_teacher",

    ),



    path(

        "teachers/<int:teacher_id>/unblock/",

        admin_unblock_teacher,

        name="admin_unblock_teacher",

    ),



    path(

        "teachers/<int:teacher_id>/delete/",

        admin_delete_teacher,

        name="admin_delete_teacher",

    ),



    path(

        "teachers/<int:teacher_id>/batches-data/",

        get_teacher_batches_data,

        name="get_teacher_batches_data",

    ),



    path(

        "teachers/<int:teacher_id>/details/",

        admin_teacher_detail_view,

        name="admin_teacher_detail",

    ),



    path(

        "teachers/<int:teacher_id>/edit/",

        admin_edit_teacher_view,

        name="admin_edit_teacher",

    ),





    # ==========================================================

    # COUPONS

    # ==========================================================



    path(

        "coupons/",

        admin_coupons_view,

        name="admin_coupons",

    ),



    path(

        "coupons/create/",

        create_coupon_view,

        name="create_coupon",

    ),



    path(

        "coupons/edit/<int:coupon_id>/",

        edit_coupon_view,

        name="edit_coupon",

    ),



    path(

        "coupons/<int:coupon_id>/toggle/",

        toggle_coupon_status_view,

        name="toggle_coupon_status",

    ),



    path(

        "coupons/<int:coupon_id>/delete/",

        delete_coupon_view,

        name="delete_coupon",

    ),





    # ==========================================================

    # ORDER MANAGEMENT

    # ==========================================================



    # ----------------------------------------------------------

    # Order list

    # ----------------------------------------------------------



    path(

        "orders/",

        admin_orders_view,

        name="admin_orders",

    ),





    # ----------------------------------------------------------

    # Persistent order selection

    # ----------------------------------------------------------



    path(

        "orders/selection/",

        admin_order_selection_view,

        name="admin_order_selection",

    ),





    # ----------------------------------------------------------

    # Create test payment scenario

    # ----------------------------------------------------------



    path(

        "orders/<int:order_id>/create-test-payment-scenario/",

        admin_create_test_payment_scenario_view,

        name="admin_create_test_payment_scenario",

    ),





    # ----------------------------------------------------------

    # Revert payment / remove student access

    # ----------------------------------------------------------



    path(

        "orders/<int:order_id>/revert-payment/",

        admin_revert_payment_view,

        name="admin_revert_payment",

    ),





    # ----------------------------------------------------------

    # Admin invoice detail

    # ----------------------------------------------------------



    path(

        "orders/invoice/<str:invoice_number>/",

        admin_invoice_detail_view,

        name="admin_invoice_detail",

    ),





    # ==========================================================

    # REFUND MANAGEMENT

    # ==========================================================



    # ----------------------------------------------------------

    # Refund list

    # ----------------------------------------------------------



    path(

        "refunds/",

        admin_refunds_view,

        name="admin_refunds",

    ),





    # ----------------------------------------------------------

    # Refund detail

    # ----------------------------------------------------------



    path(

        "refunds/<int:refund_id>/",

        admin_refund_detail_view,

        name="admin_refund_detail",

    ),





    # ----------------------------------------------------------

    # Approve / execute refund

    # ----------------------------------------------------------



    path(

        "refunds/<int:refund_id>/approve/",

        admin_approve_refund_view,

        name="admin_approve_refund",

    ),





    # ----------------------------------------------------------

    # Retry failed Razorpay refund attempt

    # ----------------------------------------------------------



    path(

        "refunds/<int:refund_id>/retry/",

        admin_retry_refund_view,

        name="admin_retry_refund",

    ),





    # ----------------------------------------------------------

    # Reject refund

    # ----------------------------------------------------------



    path(

        "refunds/<int:refund_id>/reject/",

        admin_reject_refund_view,

        name="admin_reject_refund",

    ),





    # ----------------------------------------------------------

    # Reopen rejected refund

    # ----------------------------------------------------------



    path(

        "refunds/<int:refund_id>/reopen/",

        admin_reopen_refund_view,

        name="admin_reopen_refund",

    ),





    # ----------------------------------------------------------

    # Order details

    #

    # IMPORTANT:

    # This generic order route stays AFTER the more specific

    # refund routes above.

    # ----------------------------------------------------------



    path(

        "orders/<int:order_id>/",

        admin_order_detail_view,

        name="admin_order_detail",

    ),





    # ==========================================================

    # ADMIN COURSE BUILDER

    # ==========================================================



    path(

        "batches/<int:batch_id>/subjects/<int:subject_id>/course-builder/",

        admin_course_builder_entry_view,

        name="admin_course_builder_entry",

    ),





    # ==========================================================

    # FAQ / HELP VIDEOS

    # ==========================================================



    path(

        "faq-videos/",

        admin_faq_videos_view,

        name="admin_faq_videos",

    ),



    path(

        "faq-videos/create/",

        admin_faq_video_create_view,

        name="admin_faq_video_create",

    ),



    path(

        "faq-videos/<int:video_id>/edit/",

        admin_faq_video_edit_view,

        name="admin_faq_video_edit",

    ),



    path(

        "faq-videos/<int:video_id>/toggle/",

        admin_faq_video_toggle_view,

        name="admin_faq_video_toggle",

    ),



    path(

        "faq-videos/<int:video_id>/delete/",

        admin_faq_video_delete_view,

        name="admin_faq_video_delete",

    ),



    path(

        "analytics/",

        admin_analytics_view,

        name="admin_analytics",

    ),





]
