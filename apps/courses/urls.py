from django.urls import path

from . import views


app_name = "courses"


urlpatterns = [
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

    # Lecture URLs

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
    # Document management URLs

path(
    "materials/",
    views.document_list,
    name="document_list",
),

path(
    "<int:course_id>/documents/upload/",
    views.document_upload,
    name="document_upload",
),

path(
    "<int:course_id>/documents/<int:document_id>/",
    views.document_detail,
    name="document_detail",
),

path(
    "<int:course_id>/documents/<int:document_id>/download/",
    views.document_download,
    name="document_download",
),
]