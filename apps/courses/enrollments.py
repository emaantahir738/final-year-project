"""Course membership, access rules and teacher enrollment operations."""
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Prefetch, Q

from apps.accounts.models import UserProfile
from .models import Course, CourseEnrollment, CourseJoinKey, Lecture, MCQ
from .permissions import managed_courses, require_active_course


def eligible_students():
    return get_user_model().objects.filter(is_active=True, profile__role=UserProfile.Role.STUDENT)


def available_courses(student):
    profile = getattr(student, "profile", None)
    if not student.is_active or not profile or profile.role != UserProfile.Role.STUDENT:
        raise PermissionDenied
    return Course.objects.filter(
        is_active=True, enrollments__student=student, enrollments__status=CourseEnrollment.Status.ACTIVE,
    )


def student_enrollments(student):
    # Count unique prompts just as the quiz generator does across lectures.
    return student.course_enrollments.select_related("course").annotate(
        approved_count=Count(
            "course__lectures__mcqs__fingerprint", distinct=True,
            filter=Q(course__lectures__mcqs__is_approved=True,
                     course__lectures__mcqs__source__in=MCQ.Source.values),
        ),
    ).prefetch_related(Prefetch(
        "course__lectures", queryset=Lecture.objects.only("course_id", "number", "title"),
        to_attr="lecture_list",
    )).order_by("course__code")


def search_students(queryset, query, prefix=""):
    for term in query.split():
        matches = Q()
        for field in ("username", "first_name", "last_name", "email"):
            matches |= Q(**{f"{prefix}{field}__icontains": term})
        queryset = queryset.filter(matches)
    return queryset


def writable_course(teacher, course_id):
    course = managed_courses(teacher).select_for_update().filter(pk=course_id).first()
    if not course:
        raise PermissionDenied
    require_active_course(course)
    return course


def configure_enrollment(teacher, course_id, join_id, capacity, key):
    """Save the public ID, seat limit and optional key replacement together."""
    encoded = make_password(key) if key else None
    with transaction.atomic():
        course = writable_course(teacher, course_id)
        if Course.objects.exclude(pk=course.pk).filter(join_id=join_id).exists():
            raise ValidationError({"course_id": "This course ID is already in use."})
        if capacity is not None:
            active = course.enrollments.filter(status=CourseEnrollment.Status.ACTIVE).count()
            if capacity < active:
                raise ValidationError({"capacity": f"There are already {active} active enrollments. Set a higher limit or deactivate students first."})
        course.join_id = join_id
        course.capacity = capacity
        course.save(update_fields=["join_id", "capacity", "updated_at"])
        if encoded:
            CourseJoinKey.objects.update_or_create(course=course, defaults={"key_hash": encoded})


@transaction.atomic
def disable_join_key(teacher, course_id):
    course = writable_course(teacher, course_id)
    CourseJoinKey.objects.filter(course=course).delete()


def join_course(student, course_id, key):
    if not eligible_students().filter(pk=student.pk).exists():
        raise PermissionDenied
    invalid = "Check the course ID and join key, or ask your teacher if joining is enabled."
    keys = CourseJoinKey.objects.filter(course__join_id=str(course_id).strip().upper(), course__is_active=True)
    match = keys.values_list("course_id", "key_hash").first()
    course_pk, encoded = match or (None, "")
    # Verify outside the write transaction, then check for rotation under the
    # same course lock used by key changes and manual enrollment.
    if not check_password(key, encoded):
        raise ValidationError(invalid)
    with transaction.atomic():
        course = Course.objects.select_for_update().filter(pk=course_pk, is_active=True).first()
        if not course or not keys.filter(course=course, key_hash=encoded).exists():
            raise ValidationError(invalid)
        if not eligible_students().select_for_update().filter(pk=student.pk).exists():
            raise PermissionDenied
        enrollment, created = course.enrollments.get_or_create(
            student=student, defaults={"enrolled_by": student},
        )
        if enrollment.status == CourseEnrollment.Status.INACTIVE:
            raise ValidationError("Your enrollment is inactive. Ask your teacher to reactivate it.")
        return course, created


@transaction.atomic
def enroll_students(teacher, course_id, student_ids):
    course = writable_course(teacher, course_id)
    ids = list(student_ids)
    if not ids:
        raise ValidationError("Select at least one student.")
    if len(set(ids)) != len(ids):
        raise ValidationError("Select each student only once.")
    students = eligible_students().select_for_update().filter(pk__in=ids)
    if len(students) != len(ids):
        raise ValidationError("Only active student accounts can be enrolled.")
    if course.enrollments.filter(student_id__in=ids).exists():
        raise ValidationError(
            "A selected student already has an enrollment. Reactivate inactive enrollments in the roster."
        )
    course.require_seats(len(ids))
    CourseEnrollment.objects.bulk_create([
        CourseEnrollment(student=student, course=course, enrolled_by=teacher) for student in students
    ])
    return len(ids)


@transaction.atomic
def change_status(teacher, course_id, enrollment_id, status):
    course = writable_course(teacher, course_id)
    enrollment = course.enrollments.select_for_update().filter(pk=enrollment_id).first()
    if not enrollment:
        raise PermissionDenied
    if status not in CourseEnrollment.Status.values:
        raise ValidationError("Choose a valid enrollment status.")
    if status == enrollment.status:
        raise ValidationError("This enrollment already has the requested status.")
    if status == CourseEnrollment.Status.ACTIVE:
        if not eligible_students().filter(pk=enrollment.student_id).exists():
            raise ValidationError("Only active student accounts can be reactivated.")
    enrollment.status = status
    enrollment.save(update_fields=["status", "updated_at"])
    return enrollment
