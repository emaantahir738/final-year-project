from django.urls import path

from . import views

app_name = "courses"

urlpatterns = [
    path("teacher/courses/", views.course_list, name="course_list"),
    path("teacher/courses/new/", views.course_form, name="course_create"),
    path("teacher/courses/<int:course_id>/edit/", views.course_form, name="course_edit"),
    path("teacher/courses/<int:course_id>/activate/", views.course_activation, {"active": True}, name="course_activate"),
    path("teacher/courses/<int:course_id>/deactivate/", views.course_activation, {"active": False}, name="course_deactivate"),
    path("teacher/lectures/", views.lecture_list, name="lecture_list"),
    path("teacher/lectures/new/", views.lecture_form, name="lecture_create"),
    path("teacher/lectures/<int:lecture_id>/edit/", views.lecture_form, name="lecture_edit"),
    path("teacher/topics/", views.topic_list, name="topic_list"),
    path("teacher/topics/new/", views.topic_form, name="topic_create"),
    path("teacher/topics/<int:topic_id>/edit/", views.topic_form, name="topic_edit"),
    path("teacher/catalogue/import/", views.catalogue_import, name="catalogue_import"),
    path("teacher/documents/", views.document_list, name="document_list"),
    path("teacher/documents/upload/", views.document_upload, name="document_upload"),
    path("teacher/documents/<int:document_id>/", views.document_detail, name="document_detail"),
    path("teacher/documents/<int:document_id>/extract/", views.extract_document, name="document_extract"),
    path("teacher/documents/<int:document_id>/retry/", views.retry_document, name="document_retry"),
    path("teacher/documents/<int:document_id>/retire/", views.document_retire, name="document_retire"),
    path("teacher/documents/<int:document_id>/segments/", views.segment_list, name="segment_list"),
    path("teacher/documents/<int:document_id>/segments/<int:segment_id>/edit/", views.segment_edit, name="segment_edit"),
    path("teacher/documents/<int:document_id>/segments/<int:segment_id>/verify/", views.segment_verify, name="segment_verify"),
    path("teacher/documents/<int:document_id>/segments/<int:segment_id>/exclude/", views.segment_exclude, name="segment_exclude"),
    path("teacher/documents/<int:document_id>/segments/<int:segment_id>/restore/", views.segment_restore, name="segment_restore"),
    path("teacher/documents/<int:document_id>/ready/", views.document_ready, name="document_ready"),
    path("student/courses/", views.student_catalogue, name="student_catalogue"),
    path("documents/<int:document_id>/page/<int:page_number>/", views.source_page, name="source_page"),
]
