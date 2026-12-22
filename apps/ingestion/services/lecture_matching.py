"""Local TF-IDF similarity over a single course's existing lectures."""
import math
import re
from collections import Counter

from apps.courses.models import normalize_title


STOP = set("""
    a an and are as at be by for from how in into is it of on or that the their this to
    was what when where which why with you your lecture topic example page slide section
    source material excerpt unmatched notes use using introduction
""".split())


def terms(text):
    words = re.findall(r"\w+(?:\+\+|#)?", normalize_title(text))
    tokens = []
    for word in words:
        if word in STOP or word.isdecimal():
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "is", "us")):
            word = word[:-1]
        if len(word) > 6 and word.endswith("ing"):
            word = word[:-3]
        tokens.append(word)
    return Counter(tokens)


class LectureMatcher:
    def __init__(self, lectures):
        self.lectures = list(lectures)
        if not self.lectures:
            raise ValueError("Lecture matching requires an existing catalogue.")
        documents = {}
        frequencies = Counter()
        for lecture in self.lectures:
            topics = list(lecture.topics.all()) if hasattr(lecture.topics, "all") else lecture.topics
            headings = terms(lecture.title + " " + " ".join(t.title for t in topics))
            body = terms(lecture.description + " " + " ".join(t.description for t in topics))
            documents[lecture] = (headings, body)
            frequencies.update(headings.keys() | body.keys())
        self.idf = {t: 1 + math.log((1 + len(documents)) / (1 + n)) for t, n in frequencies.items()}
        self.vectors = {lecture: self.vector(*parts) for lecture, parts in documents.items()}

    def vector(self, headings, body):
        weights = {
            t: self.idf[t] * (4 * math.log1p(headings[t]) + math.log1p(body[t]))
            for t in headings.keys() | body.keys() if t in self.idf
        }
        norm = math.sqrt(sum(w * w for w in weights.values())) or 1
        return {t: w / norm for t, w in weights.items()}

    def match(self, title, text, context="", candidates=None):
        query = self.vector(terms(title), terms(text))
        background = self.vector(terms(context), Counter())

        def score(lecture):
            vector = self.vectors[lecture]
            def cosine(values):
                return sum(vector.get(t, 0) * values[t] for t in values)
            return cosine(query) + 0.2 * cosine(background)

        ranked = sorted(((score(l), l) for l in candidates or self.lectures),
                        key=lambda pair: (-pair[0], pair[1].number))
        best, lecture = ranked[0]
        # This is a review hint, not a probability.
        uncertain = len(ranked) > 1 and (best < 0.08 or best - ranked[1][0] < 0.025)
        return lecture, uncertain
