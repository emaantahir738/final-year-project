from django import forms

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
class DocumentUploadForm(forms.Form):

    file = forms.FileField(
        label="PDF Handout",
        required=True,
        help_text=(
            "Select a valid, unencrypted PDF handout."
        ),
        widget=forms.ClearableFileInput(
            attrs={
                "class": "form-control",
                "accept": ".pdf,application/pdf",
            }
        ),
    )
        