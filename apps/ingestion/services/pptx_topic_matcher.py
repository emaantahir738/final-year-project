import re
import unicodedata


def normalize_text(text):

    text = unicodedata.normalize(
        "NFKC",
        text
    )

    text = text.casefold()

    return " ".join(text.split())


def match_slide_to_topics(slide_text, topics):

    matches = []

    for topic in topics:

        topic_title = normalize_text(
            topic.title
        )

        if len(topic_title) < 3:

            continue

        pattern = (
            r"(?<!\w)"
            + re.escape(topic_title)
            + r"(?!\w)"
        )

        for line in slide_text.splitlines():

            normalized_line = normalize_text(line)

            if re.search(
                pattern,
                normalized_line
            ):

                matches.append({

                    "topic_id": topic.pk,

                    "topic_title": topic.title,

                    "evidence": line.strip(),

                    "method": "exact_topic_title"

                })

                break

    return matches