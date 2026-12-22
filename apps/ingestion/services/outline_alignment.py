"""Plan an outline-first catalogue, then apply it only after teacher review."""
import re
from collections import defaultdict
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from apps.courses.models import Lecture, LecturePresentation, Topic, normalize_title
from apps.ingestion.models import PageSegment
from .enrichment import proposal_digest, supplement
from .english import require_english
from .lecture_matching import LectureMatcher, terms


def table_titles(text):
    """Recognize numbered syllabus tables with a separate handout start-page column."""
    if not re.search(r"lecture\s+title\s+start\s+page", text, re.I):
        return []
    rows = re.findall(r"^[ \t]*(\d+)[ \t]+(.+?)[ \t]+\d+[ \t]*$", text, re.M)
    count = re.search(r"\b(\d+)\s+lectures\b", text, re.I)
    if not rows or (count and int(count[1]) != len(rows)) or any(
        int(number) != index for index, (number, _) in enumerate(rows, 1)
    ):
        raise ValidationError("The outline table has missing or inconsistent lecture numbers. Check the PDF.")
    titles = [" ".join(title.split()) for _, title in rows]
    if any(len(title) > 255 for title in titles):
        raise ValidationError("An outline heading exceeds the lecture title length limit.")
    return titles


@dataclass(eq=False)
class Destination:
    number: int
    title: str
    description: str
    topics: list


def catalogue_state(lectures):
    return proposal_digest([
        [l.pk, l.number, l.title, l.description, l.is_verified,
         [[t.pk, t.title, t.description, t.sequence, t.is_verified] for t in l.topics.all()]]
        for l in lectures
    ])


def build_plan(lectures, drafts):
    destinations = [Destination(i, d.title, d.description, d.topics) for i, d in enumerate(drafts, 1)]
    if not destinations:
        raise ValidationError("No outline lectures were found.")
    matcher = LectureMatcher(destinations)
    by_title = defaultdict(list)
    by_topic = defaultdict(list)
    rows = {}
    for dest in destinations:
        by_title[normalize_title(dest.title)].append(dest)
        rows[dest] = {
            "number": dest.number, "title": dest.title, "description": dest.description,
            "sources": [], "topics": {}, "uncertain": False,
        }
        for topic in dest.topics:
            key = normalize_title(topic.title)
            by_topic[key].append(dest)
            entry = rows[dest]["topics"].setdefault(key, {"title": topic.title, "notes": "", "ids": []})
            entry["notes"] = supplement(entry["notes"], topic.description)

    # Strong title matches anchor nearby short sections in the same part of the
    # syllabus. A generic word such as "design" can recur in much later units.
    anchors = {}
    headings = {dest: set(terms(dest.title)) for dest in destinations}
    for i, lecture in enumerate(lectures):
        words = set(terms(lecture.title))
        exact = by_title[normalize_title(lecture.title)]
        if len(exact) == 1:
            anchors[i] = exact[0]
        elif words:
            hits = [d for d in destinations if len(words & headings[d]) >= max(2, len(words) * 0.75)]
            if len(hits) == 1:
                anchors[i] = hits[0]
    for i, lecture in enumerate(lectures):
        exact = by_title[normalize_title(lecture.title)]
        context = " ".join(t.title for t in lecture.topics.all())
        candidates = exact
        if i in anchors:
            candidates = [anchors[i]]
        elif not exact:
            start = max((j for j in anchors if j < i), default=None)
            end = min((j for j in anchors if j > i), default=None)
            if end is not None:
                lower = anchors[start].number if start is not None else 1
                candidates = destinations[lower - 1:anchors[end].number]
        primary, weak = matcher.match(lecture.title, lecture.description, context, candidates)
        row = rows[primary]
        row["sources"].append({"id": lecture.pk, "title": lecture.title, "exact": bool(exact)})
        row["uncertain"] |= weak
        row["description"] = supplement(lecture.description, row["description"])
        for topic in lecture.topics.all():
            key = topic.normalized_title
            matches = by_topic[key]
            # Preserve the original grouping unless a specific heading indicates a better home.
            words = set(terms(topic.title))
            strong = matches or [d for d in destinations if len(words & headings[d]) >= max(2, len(words) * 0.75)]
            target = primary
            if strong and primary not in strong:
                target, _ = matcher.match(topic.title, topic.description, lecture.title, strong)
            entry = rows[target]["topics"].setdefault(key, {"title": topic.title, "notes": "", "ids": []})
            entry["notes"] = supplement(topic.description, entry["notes"])
            entry["ids"].append(topic.pk)
            entry["title"] = topic.title

    for row in rows.values():
        row["sources"].sort(key=lambda s: not s["exact"])
        row["topics"] = list(row["topics"].values())
    return {"state": catalogue_state(lectures), "rows": list(rows.values())}


@transaction.atomic
def apply_plan(course, plan):
    """Course is locked by approval. Preserve references when lectures or topics merge."""
    lectures = list(course.lectures.select_for_update().order_by("number").prefetch_related(
        Prefetch("topics", queryset=Topic.objects.select_for_update().order_by("lecture_id", "sequence", "pk")),
    ))
    if catalogue_state(lectures) != plan["state"]:
        raise ValidationError("The course changed during review. Discard this plan and generate it again.")
    existing = {l.pk: l for l in lectures}
    topics = {t.pk: t for l in lectures for t in l.topics.all()}
    rows = plan["rows"]
    for row in rows:
        require_english([row["title"], row["description"], row["topics"]])
    if (sorted(s["id"] for row in rows for s in row["sources"]) != sorted(existing)
            or sorted(pk for row in rows for t in row["topics"] for pk in t["ids"]) != sorted(topics)):
        raise ValidationError("The outline plan does not account for all course content. Generate it again.")
    # Free the unique course/number slots before swaps or insertions.
    offset = max([len(rows), *[l.number for l in lectures]])
    for index, lecture in enumerate(lectures, 1):
        lecture.number = offset + index
    Lecture.objects.bulk_update(lectures, ["number"])
    updated, created, ordered = [], [], []
    now = timezone.now()
    for row in rows:
        if row["sources"]:
            lecture = existing[row["sources"][0]["id"]]
            lecture.solved_examples = [
                example for source in row["sources"] for example in existing[source["id"]].solved_examples
            ]
            updated.append(lecture)
        else:
            lecture = Lecture(course=course, discovery_source=Lecture.DiscoverySource.INFERRED)
            created.append(lecture)
        lecture.number, lecture.title = row["number"], row["title"]
        lecture.description = row["description"]
        lecture.from_outline = lecture.is_verified = True
        lecture.updated_at = now
        ordered.append(lecture)
    Lecture.objects.bulk_update(updated, ["number", "title", "description", "solved_examples", "from_outline", "is_verified", "updated_at"])
    Lecture.objects.bulk_create(created, batch_size=200)

    moved, added, redundant = [], [], []
    for row, lecture in zip(rows, ordered):
        for sequence, entry in enumerate(row["topics"], 1):
            originals = [topics[pk] for pk in entry["ids"]]
            if originals:
                # Prefer a topic already in this destination to avoid a uniqueness conflict.
                topic = next((t for t in originals if t.lecture_id == lecture.pk), originals[0])
                if len(originals) > 1 or topic.lecture_id != lecture.pk:
                    PageSegment.objects.filter(topic__in=originals).update(lecture=lecture, topic=topic)
                redundant.extend(t.pk for t in originals if t.pk != topic.pk)
                moved.append(topic)
            else:
                topic = Topic(title=entry["title"], normalized_title=normalize_title(entry["title"]),
                              discovery_source=Topic.DiscoverySource.LLM)
                added.append(topic)
            topic.lecture, topic.sequence = lecture, sequence
            topic.description, topic.is_verified, topic.updated_at = entry["notes"], True, now
        merged = [s["id"] for s in row["sources"][1:]]
        if merged:
            LecturePresentation.objects.filter(lecture_id__in=merged).update(lecture=lecture)
            PageSegment.objects.filter(lecture_id__in=merged, topic__isnull=True).update(lecture=lecture)
    Topic.objects.filter(pk__in=redundant).delete()
    Topic.objects.bulk_update(moved, ["lecture", "sequence", "description", "is_verified", "updated_at"])
    Topic.objects.bulk_create(added, batch_size=200)
    retired = course.lectures.exclude(pk__in=[l.pk for l in ordered])
    if retired.filter(mcqs__isnull=False).exists():
        raise ValidationError("This merge would remove a lecture with MCQs. Review its questions before merging.")
    if retired.filter(topics__isnull=False).exists() or retired.filter(presentations__isnull=False).exists():
        raise ValidationError("Course content changed. Review the latest outline before trying again.")
    retired.delete()
    return [l.pk for l in ordered]
