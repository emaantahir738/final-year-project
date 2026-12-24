import re
from pathlib import Path

from django import forms
from django.conf import settings
from apps.ingestion.services.pptx_validator import validate_pptx

from .enrollments import eligible_students
from .models import (
    Course,
    Document,
    Lecture,
    Topic,
    normalize_title,
)


class CourseIDField(forms.RegexField):
    def __init__(self):
        super().__init__(
            regex=r"^[A-Za-z0-9_-]+$", max_length=32, label="Course ID",
            widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
            error_messages={"invalid": "Use letters, numbers, hyphens or underscores."},
        )

    def clean(self, value):
        return super().clean(value).upper()


class CourseJoinKeyForm(forms.Form):
    course_id = CourseIDField()
    capacity = forms.IntegerField(
        label="Course capacity", required=False, min_value=1, max_value=2147483647,
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "Unlimited"}),
    )
    join_key = forms.CharField(
        label="New join key", required=False, min_length=8, max_length=128,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )


class JoinCourseForm(forms.Form):
    course_id = CourseIDField()
    join_key = forms.CharField(
        label="Join key", max_length=128,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "off"}),
    )


class EnrollmentForm(forms.Form):
    students = forms.ModelMultipleChoiceField(
        queryset=eligible_students(),
        error_messages={
            "required": "Select at least one student.",
            "invalid_choice": "Only active student accounts can be enrolled.",
            "invalid_pk_value": "Choose a valid student.",
        },
    )

    def clean_students(self):
        students = self.cleaned_data["students"]
        # ModelMultipleChoiceField normally collapses repeated identifiers.
        if len(self["students"].value()) != len(students):
            raise forms.ValidationError("Select each student only once.")
        return students


class BaseCatalogueForm(forms.ModelForm):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        for field in self.fields.values():

            if isinstance(
                field.widget,
                forms.CheckboxInput,
            ):
                field.widget.attrs["class"] = (
                    "form-check-input"
                )

            else:
                field.widget.attrs["class"] = (
                    "form-control"
                )


class CourseForm(BaseCatalogueForm):

    seats = forms.IntegerField(
        label="Number of seats", required=False, min_value=1, max_value=2147483647,
        help_text="Maximum active enrollments. Leave blank for unlimited seats.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields.pop("seats")

    def save(self, commit=True):
        course = super().save(commit=False)
        if "seats" in self.fields:
            course.capacity = self.cleaned_data["seats"]
        if commit:
            course.save()
            self.save_m2m()
        return course

    class Meta:

        model = Course

        fields = [
            "code",
            "title",
            "description",
        ]

        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 4}
            ),
        }

    def clean_code(self):

        code = self.cleaned_data["code"].strip().upper()

        queryset = Course.objects.filter(
            code__iexact=code
        )

        if self.instance.pk:

            queryset = queryset.exclude(
                pk=self.instance.pk
            )

        if queryset.exists():

            raise forms.ValidationError(
                "A course with this code already exists."
            )

        return code


class LectureForm(BaseCatalogueForm):

    class Meta:

        model = Lecture

        fields = [
            "number",
            "title",
            "description",
        ]

        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 4}
            ),
        }

    def __init__(self, *args, course, **kwargs):

        self.course = course

        super().__init__(*args, **kwargs)

    def clean_number(self):

        number = self.cleaned_data["number"]

        queryset = Lecture.objects.filter(
            course=self.course,
            number=number,
        )

        if self.instance.pk:

            queryset = queryset.exclude(
                pk=self.instance.pk
            )

        if queryset.exists():

            raise forms.ValidationError(
                "This lecture number already exists."
            )

        return number


class TopicForm(BaseCatalogueForm):

    class Meta:

        model = Topic

        fields = [
            "title",
            "sequence",
            "description",
        ]

        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 4}
            ),
        }

    def __init__(self, *args, lecture, **kwargs):

        self.lecture = lecture

        super().__init__(*args, **kwargs)

    def clean_title(self):

        title = self.cleaned_data["title"].strip()

        normalized = normalize_title(title)

        queryset = Topic.objects.filter(
            lecture=self.lecture,
            normalized_title=normalized,
        )

        if self.instance.pk:

            queryset = queryset.exclude(
                pk=self.instance.pk
            )

        if queryset.exists():

            raise forms.ValidationError(
                "This topic already exists in the lecture."
            )

        return title


class UploadForm(forms.Form):
    course = forms.ModelChoiceField(queryset=Course.objects.none())
    document_type = forms.ChoiceField(choices=Document.DocumentType.choices, label="Material type",
                                      initial=Document.DocumentType.HANDOUT)
    title = forms.CharField(max_length=255, required=False, label="Document title",
                            help_text="Changing the material type resets this title. You can edit it afterward.")
    file = forms.FileField(label="Material file", max_length=255, widget=forms.FileInput())
    lecture_number = forms.IntegerField(
        required=False, min_value=1, max_value=2147483647,
        help_text="Choose an existing lecture or leave blank to match by filename or slide text. "
                  "For example, Lec05.pptx selects Lecture 5.",
    )
    confirm_create_lecture = forms.BooleanField(required=False, label="Create the first lecture in this course")
    lecture_title = forms.CharField(max_length=255, required=False, label="New lecture title",
                                    help_text="Required only when creating the first lecture.")

    def __init__(self, *args, courses, **kwargs):
        super().__init__(*args, **kwargs)
        kind = self["document_type"].value()
        if kind in Document.DocumentType.values:
            self.initial.setdefault("title", Document.DocumentType(kind).label)
        self.fields["course"].queryset = courses.filter(is_active=True)
        self.fields["file"].widget.attrs["accept"] = (
            ".ppt,.pptx" if kind == Document.DocumentType.PPTX else ".pdf,application/pdf"
        )
        self.fields["file"].help_text = (
            f"Up to {settings.PAST_PAPER_MAX_SIZE_MB} MB for past papers or {settings.PDF_MAX_SIZE_MB} MB "
            f"for other PDFs. Maximum {settings.PDF_MAX_PAGES} pages. "
            "Password-protected PDFs are not supported."
        )
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
        self.fields["confirm_create_lecture"].widget.attrs["class"] = "form-check-input"
        if self.is_bound:
            # Keep fields from another material type out of validation.
            self.data = self.data.copy()
            if kind == Document.DocumentType.PPTX:
                self.data.pop("title", None)
            else:
                for name in ("lecture_number", "confirm_create_lecture", "lecture_title"):
                    self.data.pop(name, None)

    def clean_file(self):
        file = self.cleaned_data["file"]
        if self.cleaned_data.get("document_type") == Document.DocumentType.PPTX:
            self.pptx_result = validate_pptx(file)
        return file

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("document_type") != Document.DocumentType.PPTX:
            return cleaned_data
        course = cleaned_data.get("course")
        lecture_number = cleaned_data.get("lecture_number")
        presentation = cleaned_data.get("file")
        if presentation and "lecture_number" not in self.errors:
            numbers = {
                int(value) for value in re.findall(
                    r"(?<![a-z])lec(?:ture)?[\s._#-]*([0-9]{1,9})(?![0-9])",
                    Path(presentation.name).stem, re.IGNORECASE,
                )
            }
            # A reused deck can still carry the original lecture number in its name.
            # An explicit destination takes precedence for a known file.
            known = course and course.documents.filter(
                document_type=Document.DocumentType.PPTX, file_hash=self.pptx_result["file_hash"],
            )
            if not lecture_number:
                if course and known.filter(lecture_presentation__lecture__course=course).exists():
                    return cleaned_data
                if not numbers and course and (course.lectures.count() > 1 or known.exists()):
                    return cleaned_data
                if len(numbers) != 1 or 0 in numbers:
                    self.add_error("lecture_number", "Enter the lecture number for this presentation.")
                    return cleaned_data
                lecture_number = cleaned_data["lecture_number"] = numbers.pop()
            elif len(numbers) == 1 and lecture_number not in numbers and course and not known.exists():
                self.add_error("lecture_number", "The file name indicates a different lecture. Check the number or rename the file.")
                return cleaned_data

        if course and lecture_number and not course.lectures.filter(number=lecture_number).exists():
            if course.lectures.exists():
                self.add_error("lecture_number", "Select an existing lecture number or add the lecture to the course first.")
                return cleaned_data
            if not cleaned_data.get("confirm_create_lecture"):
                self.add_error("confirm_create_lecture", "This lecture does not exist. Please confirm its creation.")
            if not cleaned_data.get("lecture_title"):
                self.add_error("lecture_title", "Please enter a title for the new lecture.")
        return cleaned_data
