import re
from pathlib import Path

from django import forms
from apps.ingestion.services.pptx_validator import validate_pptx

from .models import (
    Course,
    Lecture,
    Topic,
    normalize_title,
)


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
class PowerPointUploadForm(forms.Form):

    course = forms.ModelChoiceField(
        queryset=Course.objects.none(),
        label="Select Course",
        widget=forms.Select(
            attrs={"class": "form-select"}
        )
    )

    lecture_number = forms.IntegerField(
        label="Lecture Number",
        required=False,
        min_value=1,
<<<<<<< HEAD
        max_value=2147483647,
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "placeholder": "e.g. 5"
=======
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "placeholder": "Leave blank for automatic matching"
>>>>>>> agents/1-add-back-button-on-almost-every-screen
            }
        )
    )

    presentation = forms.FileField(
        label="PowerPoint Presentation",
        widget=forms.ClearableFileInput(
            attrs={
                "class": "form-control",
<<<<<<< HEAD
                "accept": ".ppt,.pptx"
=======
                "accept": ".pptx"
>>>>>>> agents/1-add-back-button-on-almost-every-screen
            }
        )
    )

    confirm_create_lecture = forms.BooleanField(
        label="Create lecture if it does not exist",
        required=False,
        widget=forms.CheckboxInput(
            attrs={"class": "form-check-input"}
        )
    )

    lecture_title = forms.CharField(
        label="New Lecture Title",
        max_length=255,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Enter new lecture title"
            }
        )
    )

    def __init__(self, *args, courses=None, **kwargs):

        super().__init__(*args, **kwargs)

        self.lecture_exists = False

        if courses is not None:

            self.fields["course"].queryset = courses
<<<<<<< HEAD

=======
>>>>>>> agents/1-add-back-button-on-almost-every-screen
    def clean_presentation(self):

        file = self.cleaned_data["presentation"]

        course = self.cleaned_data.get("course")

        self.pptx_result = validate_pptx(
            file,
            course=course
        )

        return file

    def clean(self):

        cleaned_data = super().clean()

        course = cleaned_data.get("course")

<<<<<<< HEAD
        lecture_number = cleaned_data.get("lecture_number")
        presentation = cleaned_data.get("presentation")
        if presentation and "lecture_number" not in self.errors:
            numbers = {
                int(value) for value in re.findall(
                    r"(?<![a-z])lec(?:ture)?[\s._#-]*([0-9]{1,9})(?![0-9])",
                    Path(presentation.name).stem, re.IGNORECASE,
                )
            }
            if not lecture_number:
                if len(numbers) != 1 or 0 in numbers:
                    self.add_error("lecture_number", "Enter the lecture number for this presentation.")
                    return cleaned_data
                lecture_number = cleaned_data["lecture_number"] = numbers.pop()
            elif len(numbers) == 1 and lecture_number not in numbers:
                self.add_error("lecture_number", "The file name indicates a different lecture. Check the number or rename the file.")
                return cleaned_data
=======
        lecture_number = cleaned_data.get(
            "lecture_number"
        )
>>>>>>> agents/1-add-back-button-on-almost-every-screen

        confirm_create = cleaned_data.get(
            "confirm_create_lecture"
        )

        lecture_title = cleaned_data.get(
            "lecture_title"
        )

<<<<<<< HEAD
=======
        if course and lecture_number is None and not course.lectures.exists():
            self.add_error("lecture_number", "Enter a lecture number to create the first lecture.")

>>>>>>> agents/1-add-back-button-on-almost-every-screen
        if course and lecture_number:

            self.lecture_exists = Lecture.objects.filter(
                course=course,
                number=lecture_number
            ).exists()

            if not self.lecture_exists:
<<<<<<< HEAD
=======
                if course.lectures.exists():
                    self.add_error("lecture_number", "Select an existing lecture number from this course.")
                    return cleaned_data
>>>>>>> agents/1-add-back-button-on-almost-every-screen

                if not confirm_create:

                    self.add_error(
                        "confirm_create_lecture",
                        "This lecture does not exist. "
                        "Please confirm its creation."
                    )

                if not lecture_title:

                    self.add_error(
                        "lecture_title",
                        "Please enter a title for the new lecture."
                    )

        return cleaned_data
