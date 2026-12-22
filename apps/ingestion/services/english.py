"""Local checks for generated teaching text. Never modify uploaded source material."""
from django.core.exceptions import ValidationError

from apps.courses.validators import is_english


ENGLISH_ONLY = (
    "Write all headings, notes, questions, options, examples and explanations strictly in English. "
    "Translate non-English material into English even if the source mixes languages. "
    "Do not transliterate non-English prose. Preserve technical identifiers, formulas and notation. "
)


def require_english(value):
    if isinstance(value, dict):
        for field in value.values():
            require_english(field)
    elif isinstance(value, (list, tuple)):
        for item in value:
            require_english(item)
    elif isinstance(value, str) and not is_english(value):
        raise ValidationError("Non-English content detected. Regenerate the material in English before approval.")
