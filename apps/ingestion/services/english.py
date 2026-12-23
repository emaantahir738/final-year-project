"""Local checks for generated teaching text. Never modify uploaded source material."""
import re

from django.core.exceptions import ValidationError

from apps.courses.validators import is_english


ENGLISH_ONLY = (
    "Write all headings, notes, questions, options, examples and explanations strictly in English. "
    "Translate non-English material into English even if the source mixes languages. "
    "Do not transliterate non-English prose. Preserve technical identifiers, formulas and notation. "
)


def solution_prose(question, steps, answer):
    """An explanation may repeat a string from the question without its quotes."""
    literals = set(re.findall(r"""["'\x60\u2018\u201c]([A-Za-z_][A-Za-z_0-9]*)["'\x60\u2019\u201d]""", question))
    fields = [*steps, answer]
    if not literals:
        return fields

    def mask(match):
        token = match.group()
        return " " if token in literals else token

    return [re.sub(r"\b\w+\b", mask, field) for field in fields]


def require_english(value):
    if isinstance(value, dict):
        for field in value.values():
            require_english(field)
    elif isinstance(value, (list, tuple)):
        for item in value:
            require_english(item)
    elif isinstance(value, str) and not is_english(value):
        raise ValidationError("Non-English content detected. Regenerate the material in English before approval.")
