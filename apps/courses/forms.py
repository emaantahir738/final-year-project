import csv
import io
import re

from django import forms
from django.core.exceptions import ValidationError

from .models import Course, Lecture, PageSegment, Topic, normalize_keywords


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ("code", "title")

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()


class LectureForm(forms.ModelForm):
    class Meta:
        model = Lecture
        fields = ("course", "number", "title")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = Course.objects.order_by("code")

    def clean_number(self):
        number = self.cleaned_data["number"]
        if number <= 0:
            raise ValidationError("Lecture number must be greater than zero.")
        return number


class TopicForm(forms.ModelForm):
    keyword_text = forms.CharField(
        required=False,
        label="Keywords",
        help_text="Separate keywords with semicolons.",
        widget=forms.TextInput(attrs={"placeholder": "stack; LIFO; push; pop"}),
    )

    class Meta:
        model = Topic
        fields = ("lecture", "name", "slug")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lecture"].queryset = Lecture.objects.select_related("course").order_by("course__code", "number")
        if self.instance and self.instance.pk:
            self.fields["keyword_text"].initial = "; ".join(self.instance.keywords)

    def clean_keyword_text(self):
        values = self.cleaned_data["keyword_text"].split(";")
        if any(len(value) > 100 for value in values):
            raise ValidationError("Each keyword must be 100 characters or fewer.")
        return normalize_keywords(values)

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.keywords = self.cleaned_data["keyword_text"]
        if commit:
            instance.save()
        return instance


class CatalogueImportForm(forms.Form):
    course = forms.ModelChoiceField(queryset=Course.objects.order_by("code"))
    csv_file = forms.FileField(label="Catalogue CSV")

    def clean_csv_file(self):
        file = self.cleaned_data["csv_file"]
        if file.size > 2 * 1024 * 1024:
            raise ValidationError("CSV file must be no larger than 2 MB.")
        if file.size == 0:
            raise ValidationError("CSV file is empty.")
        return file


class DocumentUploadForm(forms.Form):
    course = forms.ModelChoiceField(queryset=Course.objects.order_by("code"))
    kind = forms.ChoiceField(choices=(("HANDOUT", "Course handout"), ("PAST_PAPER", "Past paper")))
    file = forms.FileField()


class SegmentReviewForm(forms.ModelForm):
    class Meta:
        model = PageSegment
        fields = ("text", "lecture", "topic")
        widgets = {"text": forms.Textarea(attrs={"rows": 12})}

    def __init__(self, *args, document, **kwargs):
        super().__init__(*args, **kwargs)
        self.document = document
        lectures = Lecture.objects.filter(course=document.course).order_by("number")
        self.fields["lecture"].queryset = lectures
        lecture_id = self.data.get("lecture") or getattr(self.instance, "lecture_id", None)
        self.fields["topic"].queryset = Topic.objects.filter(lecture_id=lecture_id).order_by("name")

    def clean(self):
        cleaned = super().clean()
        lecture = cleaned.get("lecture")
        topic = cleaned.get("topic")
        if lecture and lecture.course_id != self.document.course_id:
            self.add_error("lecture", "Choose a lecture from this document's course.")
        if topic and (not lecture or topic.lecture_id != lecture.pk):
            self.add_error("topic", "Choose a topic from the selected lecture.")
        return cleaned


def parse_catalogue_csv(uploaded_file, course):
    required = ("lecture_number", "lecture_title", "topic_name", "topic_slug", "keywords")
    try:
        text = uploaded_file.read().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError("CSV must use UTF-8 encoding.") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None or any(header not in reader.fieldnames for header in required):
        raise ValidationError("CSV must include: " + ", ".join(required) + ".")
    rows = []
    errors = []
    lecture_data = {}
    topic_data = {}
    for row_number, row in enumerate(reader, 2):
        if row_number > 5001:
            errors.append("CSV may contain no more than 5,000 data rows.")
            break
        try:
            number = int((row.get("lecture_number") or "").strip())
            if number <= 0:
                raise ValueError
        except ValueError:
            errors.append(f"Row {row_number}: lecture_number must be a positive integer.")
            continue
        title = (row.get("lecture_title") or "").strip()
        name = (row.get("topic_name") or "").strip()
        slug = (row.get("topic_slug") or "").strip()
        keywords = normalize_keywords((row.get("keywords") or "").split(";"))
        if not title or not name or not slug or len(title) > 255 or len(name) > 255:
            errors.append(f"Row {row_number}: lecture title, topic name, and topic slug are required.")
            continue
        if len(slug) > 255 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            errors.append(f"Row {row_number}: topic_slug is invalid.")
            continue
        if number in lecture_data and lecture_data[number] != title:
            errors.append(f"Row {row_number}: lecture {number} conflicts with its earlier title.")
            continue
        lecture_data[number] = title
        key = (number, slug)
        topic = (name, tuple(keywords))
        if key in topic_data and topic_data[key] != topic:
            errors.append(f"Row {row_number}: topic slug '{slug}' has conflicting metadata.")
            continue
        topic_data[key] = topic
        rows.append((row_number, number, title, name, slug, keywords))
    if not rows and not errors:
        errors.append("CSV must contain at least one data row.")
    for number, title in lecture_data.items():
        existing = Lecture.objects.filter(course=course, number=number).first()
        if existing and existing.title != title:
            errors.append(f"Lecture {number}: existing title conflicts with '{title}'.")
    for _, number, _, name, slug, keywords in rows:
        lecture = Lecture.objects.filter(course=course, number=number).first()
        if not lecture:
            continue
        existing = Topic.objects.filter(lecture=lecture, slug=slug).first()
        if existing and (existing.name != name or existing.keywords != keywords):
            errors.append(f"Topic '{slug}' in lecture {number}: existing metadata conflicts.")
    if errors:
        raise ValidationError(errors)
    return lecture_data, topic_data
