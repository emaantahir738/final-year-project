from django.db import transaction
from django.shortcuts import get_object_or_404

from .models import Course, Topic
from .permissions import managed_courses, require_active_course


def suggested_code(code):
    limit = Course._meta.get_field("code").max_length
    suffix = "-COPY"
    number = 1
    while Course.objects.filter(code__iexact=code[:limit - len(suffix)] + suffix).exists():
        number += 1
        suffix = f"-COPY-{number}"
    return code[:limit - len(suffix)] + suffix


@transaction.atomic
def copy_course(source, destination, user):
    source = get_object_or_404(managed_courses(user).select_for_update(), pk=source.pk)
    require_active_course(source)
    destination.created_by = user
    destination.save(force_insert=True)
    for lecture in source.lectures.prefetch_related("topics"):
        copied = destination.lectures.create(
            number=lecture.number,
            title=lecture.title,
            description=lecture.description,
            discovery_source=lecture.discovery_source,
            is_verified=lecture.is_verified,
        )
        Topic.objects.bulk_create([
            Topic(
                lecture=copied,
                sequence=topic.sequence,
                title=topic.title,
                normalized_title=topic.normalized_title,
                description=topic.description,
                discovery_source=topic.discovery_source,
                is_verified=topic.is_verified,
            )
            for topic in lecture.topics.all()
        ])
    return destination
