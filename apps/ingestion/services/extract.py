import logging
import re
from pathlib import Path

import fitz
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.courses.models import Document, Lecture, Topic, normalize_heading
from apps.courses.storage import PrivateDocumentStorage

logger = logging.getLogger(__name__)
LECTURE_HEADING = re.compile(r"^\s*lecture(?:\s+(?:no\.?|number))?\s*[:#-]?\s*(\d+)\b", re.IGNORECASE)


def _page_text(document, page_number):
    page = document.load_page(page_number)
    text = page.get_text("text", sort=True)
    if len(text.strip()) < 20:
        try:
            import pdfplumber

            with pdfplumber.open(document.name) as fallback:
                alternative = fallback.pages[page_number].extract_text(layout=True) or ""
            if len(alternative.strip()) > len(text.strip()):
                text = alternative
        except Exception:
            logger.warning("Fallback PDF text extraction failed", extra={"page_number": page_number + 1})
    lines = [re.sub(r"[ \t]+", " ", line).rstrip() for line in text.splitlines()]
    return "\n".join(lines).strip()


def _suggest_topic(text, lecture):
    if not lecture:
        return None
    normalized = normalize_heading(text)
    candidates = []
    for topic in Topic.objects.filter(lecture=lecture):
        name = normalize_heading(topic.name)
        score = 3 if name and name in normalized else 0
        matches = sum(1 for keyword in topic.keywords if normalize_heading(keyword) and normalize_heading(keyword) in normalized)
        if matches >= 2:
            score += min(matches, 3)
        if score:
            candidates.append((score, topic.pk))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        return None
    return candidates[0][1]


def extract_handout(document_id, on_progress=lambda _progress: None):
    record = Document.objects.select_related("course").get(pk=document_id)
    if record.kind != Document.Kind.HANDOUT:
        raise ValidationError("Only handouts can be extracted.")
    if record.status != Document.Status.PROCESSING:
        raise ValidationError("Only documents queued for processing can be extracted.")
    storage = PrivateDocumentStorage()
    path = Path(storage.path(record.file.name)).resolve()
    root = Path(storage.location).resolve()
    if root not in path.parents or not path.is_file():
        raise ValidationError("The private source document is unavailable.")
    lectures = {lecture.number: lecture for lecture in Lecture.objects.filter(course=record.course)}
    segments = []
    current_lecture = None
    try:
        pdf = fitz.open(str(path))
    except (fitz.FileDataError, RuntimeError, ValueError) as exc:
        raise ValidationError("The source document is not a readable PDF.") from exc
    with pdf:
        if pdf.is_encrypted:
            raise ValidationError("Password-protected PDFs cannot be processed.")
        page_count = pdf.page_count
        if page_count > settings.MAX_PDF_PAGES:
            raise ValidationError("The PDF exceeds the configured page limit.")
        for page_index in range(page_count):
            text = _page_text(pdf, page_index)
            warnings = []
            if not text:
                warnings.append("No extractable text was found on this physical PDF page.")
                page_chunks = [""]
            else:
                lines = text.splitlines()
                starts = []
                for index, line in enumerate(lines):
                    match = LECTURE_HEADING.match(line)
                    if match:
                        starts.append((index, int(match.group(1))))
                if starts:
                    if not starts or starts[0][0] > 0:
                        starts.insert(0, (0, current_lecture.number if current_lecture else None))
                    page_chunks = []
                    for position, (start, number) in enumerate(starts):
                        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
                        chunk = "\n".join(lines[start:end]).strip()
                        page_chunks.append((chunk, number))
                else:
                    page_chunks = [(text, current_lecture.number if current_lecture else None)]
            normalized_chunks = []
            for entry in page_chunks:
                chunk, number = entry if isinstance(entry, tuple) else (entry, None)
                lecture = lectures.get(number) if number is not None else current_lecture
                if number is not None:
                    current_lecture = lecture
                    if not lecture:
                        warnings.append(f"Lecture {number} is not present in the course catalogue.")
                elif lecture is None:
                    warnings.append("Lecture mapping is ambiguous; teacher review is required.")
                if not chunk:
                    warnings.append("This page is blank or contains no extractable text.")
                topic_id = _suggest_topic(chunk, lecture) if lecture and chunk else None
                if lecture and chunk and topic_id is None:
                    warnings.append("Topic mapping is unavailable or ambiguous.")
                normalized_chunks.append((chunk, lecture, topic_id))
            for segment_number, (chunk, lecture, topic_id) in enumerate(normalized_chunks, 1):
                segments.append({
                    "page_number": page_index + 1,
                    "segment_number": segment_number,
                    "text": chunk,
                    "lecture_id": lecture.pk if lecture else None,
                    "topic_id": topic_id,
                    "warnings": sorted(set(warnings)),
                })
            on_progress({"completed": page_index + 1, "total": page_count})
    return {"document_id": record.pk, "page_count": page_count, "segments": segments}
