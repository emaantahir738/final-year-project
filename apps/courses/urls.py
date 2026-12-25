from django.urls import path

from . import forum, materials, mcqs, outlines, views


app_name = "courses"


urlpatterns = [
    path("forum/", forum.discussion_forum, name="discussion_forum"),
    path("my/", views.my_courses, name="my_courses"),
    path("my/<int:course_id>/lectures/", views.student_lectures, name="student_lectures"),
    path("my/<int:course_id>/lectures/<int:lecture_id>/", views.student_lecture, name="student_lecture"),
    path("my/enrollment/", views.student_enrollment, name="student_enrollment"),
    path("enrollments/", views.enrollment_management, name="enrollment_management"),
    path("<int:course_id>/enrollments/key/", views.course_join_key, name="course_join_key"),
    path("<int:course_id>/enrollments/", views.manage_enrollments, name="manage_enrollments"),
    path("<int:course_id>/enrollments/<int:enrollment_id>/status/",
         views.enrollment_status, name="enrollment_status"),
    path("mcqs/", mcqs.bank, name="mcqs"),
    path("<int:course_id>/mcqs/", mcqs.bank, name="course_mcqs"),
    path("<int:course_id>/mcqs/<int:lecture_id>/", mcqs.bank, name="lecture_mcqs"),
    path("<int:course_id>/mcqs/<int:lecture_id>/approve-all/", mcqs.approve_all, name="approve_all_mcqs"),
    path("mcqs/<int:pk>/review/", mcqs.review, name="review_mcq"),
    path("materials/<int:pk>/create-content/", views.create_outline_content, name="create_outline_content"),
    path("<int:course_id>/outlines/", outlines.course_outlines, name="course_outlines"),
    path("materials/<int:pk>/outlines/", outlines.workspace, name="outlines"),
    path("materials/<int:pk>/outlines/<int:version>/", outlines.workspace, name="outline_version"),
    path("materials/<int:pk>/outlines/<int:version>/export/", outlines.download, name="outline_export"),
    path("materials/", materials.document_list, name="document_list"),
    path("materials/upload/", materials.upload, name="material_upload"),
    path("materials/pptx/upload/", materials.upload, {"legacy_slides": True}, name="pptx_upload"),
    path("materials/<int:pk>/", materials.detail, name="document_detail"),
    path("materials/<int:pk>/enrich/", views.enrich_lectures, name="enrich_lectures"),
    path("materials/<int:pk>/preview/", materials.serve, name="document_preview"),
    path("materials/<int:pk>/download/", materials.serve, {"download": True}, name="document_download"),
    path("materials/<int:pk>/archive/", materials.archive, name="document_archive"),
    path("materials/<int:pk>/restore/", materials.archive, {"restore": True}, name="document_restore"),
    path("materials/<int:pk>/delete/", materials.delete, name="document_delete"),
    path("materials/<int:pk>/delete/confirm/", materials.confirm_delete, name="document_confirm_delete"),
# Course deletion

path(
    "<int:course_id>/delete/",
    views.course_delete,
    name="course_delete",
),

# Lecture deletion

path(
    "<int:course_id>/lectures/<int:lecture_id>/delete/",
    views.lecture_delete,
    name="lecture_delete",
),

# Topic deletion

path(
    "<int:course_id>/lectures/<int:lecture_id>/topics/<int:topic_id>/delete/",
    views.topic_delete,
    name="topic_delete",
),

    # Course URLs

    path(
        "",
        views.course_list,
        name="course_list",
    ),

    path(
        "create/",
        views.course_create,
        name="course_create",
    ),

    path(
        "<int:course_id>/",
        views.course_detail,
        name="course_detail",
    ),

    path(
        "<int:course_id>/duplicate/",
        views.course_duplicate,
        name="course_duplicate",
    ),

    path(
        "<int:course_id>/edit/",
        views.course_edit,
        name="course_edit",
    ),

    path(
        "<int:course_id>/archive/",
        views.course_set_active,
        {"active": False},
        name="course_archive",
    ),

    path(
        "<int:course_id>/restore/",
        views.course_set_active,
        {"active": True},
        name="course_restore",
    ),

    path("<int:course_id>/handouts/<int:document_id>/approve/", views.approve_handout, name="approve_handout"),

    # Lecture URLs
    path("<int:course_id>/documents/upload/", views.document_upload, name="document_upload"),
    path("<int:course_id>/handouts/", views.upload_handout, name="upload_handout"),

    path(
        "<int:course_id>/lectures/create/",
        views.lecture_create,
        name="lecture_create",
    ),

    path(
        "<int:course_id>/lectures/<int:lecture_id>/edit/",
        views.lecture_edit,
        name="lecture_edit",
    ),

    # Topic URLs

    path(
        "<int:course_id>/lectures/<int:lecture_id>/topics/create/",
        views.topic_create,
        name="topic_create",
    ),

    path(
        "<int:course_id>/lectures/<int:lecture_id>/topics/<int:topic_id>/edit/",
        views.topic_edit,
        name="topic_edit",
    ),
]
