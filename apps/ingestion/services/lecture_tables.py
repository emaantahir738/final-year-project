"""Read numbered lecture lists without inferring titles or counts from a model."""
import re
from typing import NamedTuple

from django.core.exceptions import ValidationError


class LectureRow(NamedTuple):
    number: int
    title: str
    page: int | None


COUNT = re.compile(r"\b(\d{1,4}) lectures\b", re.I)
HEADER = re.compile(r"lecture (?:no\.?|number|#) (?:lecture )?title(?: (?:start )?page)?$", re.I)
ROW = re.compile(r"(\d{1,4})[.)]? (.+)")
HEADING = re.compile(r"lecture (?:no\.? )?(\d{1,4})(?: *[.:\-–—] *| +)(.+)", re.I)


def lecture_rows(text):
    lines = [" ".join(line.split()) for line in text.splitlines()]
    counts = {int(match[1]) for line in lines if (match := COUNT.search(line))}
    header = next((line for line in lines if HEADER.fullmatch(line)), None)
    has_pages = header and header.lower().endswith("page")
    rows = []
    in_table = False
    for line in lines:
        if HEADER.fullmatch(line):
            in_table = True
            continue
        if COUNT.match(line) or re.fullmatch(r"\d+ */ *\d+", line):
            continue
        match = ROW.fullmatch(line) if in_table else HEADING.fullmatch(line)
        if not header and counts and not match:
            match = ROW.fullmatch(line)
        if not match:
            continue
        number, title = match.groups()
        page = None
        if has_pages:
            title, _, value = title.rpartition(" ")
            if not value.isdecimal() or len(value) > 7 or int(value) == 0:
                raise ValidationError(f"Could not read the starting page for lecture {number}.")
            page = int(value)
        if not title or len(title) > 255 or "\x00" in title:
            raise ValidationError(f"Check the title for lecture {number}.")
        rows.append(LectureRow(int(number), title, page))

    if not header and not rows:
        return []
    if not rows or (counts and counts != {len(rows)}):
        expected = f" of {min(counts)}" if counts else ""
        raise ValidationError(f"Read {len(rows)}{expected} lecture rows. Check the outline before retrying.")
    for expected, row in enumerate(rows, 1):
        if row.number != expected:
            raise ValidationError(f"Expected lecture {expected} but found {row.number}. Check the outline numbering.")
    return rows
