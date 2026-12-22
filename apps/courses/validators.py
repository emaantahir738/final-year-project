"""Offline language checks for lecture and topic text, including mixed passages."""
import re
import unicodedata
from functools import lru_cache

from django.core.exceptions import ValidationError
from lingua import Language, LanguageDetectorBuilder


ROMANIZED_MARKERS = {
    "yeh", "kya", "kaise", "mein", "karna", "karte", "hota",
    "hoti", "hai", "hain", "nahi", "liye", "samjho",
}

# Strip only from the detector's input. In particular, split sentences *after*
# recognizing member access and namespaces, so ios::in and file.open stay whole.
_TECHNICAL_TOKEN = re.compile(
    r"""
    \\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})
    | \b(?i:0x[0-9a-f][0-9a-f_']*[ul]* | 0b[01][01_']*[ul]* | 0o[0-7_]+
             | [0-9a-f]+h | [0-9a-f]+_16)\b
    | \b[A-F0-9]{2,}\b
    | \b[a-zA-Z_]\w*(?:(?:::|->|\.)[a-zA-Z_]\w*)+(?=\s*\(|\b)
    | \b[a-zA-Z_]\w*(?=\s*[\[(])
    | \b(?:int|float|double|void|char|bool|long|short|auto|size_t|unsigned|signed)
        [ \t]+[*&]*[a-zA-Z_]\w*\b
    | \b(?:cin|cout|cerr|endl|nullptr|NULL)\b
    | \b[a-zA-Z_]\w*(?=[ \t]*(?:<<|>>|\+\+|--|[+*/%&|^-]?=(?!=)))
    """,
    re.VERBOSE,
)


@lru_cache(maxsize=1)
def _detector():
    # Scripts outside the Latin alphabet are checked separately below.
    return LanguageDetectorBuilder.from_languages(
        Language.ENGLISH, Language.SPANISH, Language.FRENCH, Language.GERMAN,
        Language.ITALIAN, Language.PORTUGUESE, Language.DUTCH, Language.TURKISH,
        Language.INDONESIAN, Language.POLISH, Language.ROMANIAN, Language.VIETNAMESE,
    ).build()


def is_english(value):
    text = unicodedata.normalize("NFKC", value)
    # A single Greek variable can appear next to an English variable, as in 2πr.
    previous_greek = False
    for char in text:
        name = unicodedata.name(char, "") if char.isalpha() and not char.isascii() else ""
        greek = "GREEK" in name
        if name and "LATIN" not in name and (not greek or previous_greek):
            return False
        previous_greek = greek

    text = _TECHNICAL_TOKEN.sub(" ", text)
    # Check each passage so an English introduction cannot mask a translated paragraph.
    for passage in re.split(r"[.!?\n:;]+", text):
        words = re.findall(r"[a-z]{2,}", passage.lower())
        if not words:
            continue
        # Romanized Hindi and Urdu use Latin letters and can include English code terms.
        if len(set(words) & ROMANIZED_MARKERS) >= 2:
            return False
        scores = _detector().compute_language_confidence_values(passage)
        english = next(score.value for score in scores if score.language == Language.ENGLISH)
        # Shared technical terms give close scores, particularly in short headings.
        if len(words) == 1 and scores[0].value < 0.7:
            continue
        margin = 3 if len(words) < 4 else 2
        if scores[0].value > margin * english:
            return False
    return True


def validate_english(value):
    if not is_english(value):
        raise ValidationError("Please write this in English only.", code="non_english")
