"""Render a small, escaped subset of plain-text lecture formatting."""
from django import template

register = template.Library()


@register.inclusion_tag("courses/lecture_notes.html")
def render_notes(text):
    blocks = []
    for paragraph in text.replace("\r\n", "\n").split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        lines = paragraph.splitlines()
        if len(lines) == 1 and paragraph.startswith("## "):
            blocks.append({"heading": paragraph[3:]})
        elif all(line.startswith("- ") for line in lines):
            blocks.append({"bullets": [line[2:] for line in lines]})
        else:
            blocks.append({"text": paragraph})
    return {"blocks": blocks}
