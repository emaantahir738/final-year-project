from hashlib import sha256

from django.db import migrations, models


def preserve_slide_merges(apps, schema_editor):
    """Keep the source visibility of lectures merged before PDF merging was added."""
    db = schema_editor.connection.alias
    lectures = apps.get_model("courses", "Lecture").objects.using(db)
    jobs = apps.get_model("ingestion", "ProcessingJob").objects.using(db).filter(
        status="succeeded", document__approved_at__isnull=False,
        processing_report__merge_lecture__isnull=False,
    ).order_by("-pk")
    previous = {}
    for course_id, document_id, proposals in jobs.values_list(
        "document__course_id", "document_id", "processing_report__proposals",
    ).iterator():
        for change in proposals or []:
            if not change.get("notes") or "original" not in change:
                continue
            lecture = lectures.filter(course_id=course_id, pk=change["id"]).first()
            if not lecture:
                continue
            current = previous.get(lecture.pk, lecture.description)
            if current != change["notes"] and not current.startswith(change["notes"] + "\n\n"):
                continue
            original = change["original"]
            previous[lecture.pk] = original["notes"]
            if not lecture.merged_sources:
                lecture.merged_sources = {
                    "notes": sha256(lecture.description.encode()).hexdigest(),
                    "topics": [sha256((t["title"] + "\0" + t["notes"]).encode()).hexdigest()
                               for t in original["topics"]],
                    "documents": [],
                }
            lecture.merged_sources["documents"].append(document_id)
            lecture.save(using=db, update_fields=["merged_sources"])


class Migration(migrations.Migration):
    dependencies = [("courses", "0013_lecture_solved_examples")]

    operations = [
        migrations.AddField(
            model_name="lecture",
            name="merged_sources",
            field=models.JSONField(default=dict, editable=False),
        ),
        migrations.RunPython(preserve_slide_merges, migrations.RunPython.noop),
    ]
