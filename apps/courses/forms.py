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
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "placeholder": "Leave blank for automatic matching"
            }
        )
    )

    presentation = forms.FileField(
        label="PowerPoint Presentation",
        widget=forms.ClearableFileInput(
            attrs={
                "class": "form-control",
                "accept": ".pptx"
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

        lecture_number = cleaned_data.get(
            "lecture_number"
        )

        confirm_create = cleaned_data.get(
            "confirm_create_lecture"
        )

        lecture_title = cleaned_data.get(
            "lecture_title"
        )

        if course and lecture_number is None and not course.lectures.exists():
            self.add_error("lecture_number", "Enter a lecture number to create the first lecture.")

        if course and lecture_number:

            self.lecture_exists = Lecture.objects.filter(
                course=course,
                number=lecture_number
            ).exists()

            if not self.lecture_exists:
                if course.lectures.exists():
                    self.add_error("lecture_number", "Select an existing lecture number from this course.")
                    return cleaned_data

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
