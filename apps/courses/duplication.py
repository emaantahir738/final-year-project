from itertools import batched

from django.db import transaction
from django.shortcuts import get_object_or_404

from .models import Course, Lecture, Topic
from .permissions import managed_courses, require_active_course
from .validators import validate_english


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
    originals = source.lectures.order_by("number")
    # Bound memory even for courses with long generated notes.
    for group in batched(originals.iterator(chunk_size=100), 100):
        for lecture in group:
            validate_english(lecture.title)
            validate_english(lecture.description)
        copies = Lecture.objects.bulk_create([
            Lecture(course=destination, number=item.number, title=item.title,
                    description=item.description, solved_examples=item.solved_examples, discovery_source=item.discovery_source,
                    merged_sources={**item.merged_sources, "documents": []} if item.merged_sources else {},
                    is_verified=item.is_verified, from_outline=item.from_outline)
            for item in group
        ])
        mapping = {item.pk: copy.pk for item, copy in zip(group, copies)}
        topics = Topic.objects.filter(lecture_id__in=mapping).order_by("lecture_id", "sequence", "pk")
        for batch in batched(topics.iterator(chunk_size=200), 200):
            for topic in batch:
                validate_english(topic.title)
                validate_english(topic.description)
            Topic.objects.bulk_create([
                Topic(lecture_id=mapping[item.lecture_id], sequence=item.sequence,
                      title=item.title, normalized_title=item.normalized_title,
                      description=item.description, discovery_source=item.discovery_source,
                      is_verified=item.is_verified)
                for item in batch
            ])
    return destination
