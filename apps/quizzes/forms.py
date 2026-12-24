from django import forms

from apps.courses.models import MCQ, Course
from . import services


class QuizForm(forms.Form):
    course = forms.ModelChoiceField(queryset=Course.objects.none(), empty_label=None)
    scope = forms.ChoiceField(label="Coverage", choices=[
        ("course", "Complete course"), ("single", "Individual lecture"), ("range", "Lecture range"),
    ])
    lecture_start = forms.TypedChoiceField(label="First lecture", coerce=int, required=False)
    lecture_end = forms.TypedChoiceField(label="Last lecture", coerce=int, required=False)
    source = forms.ChoiceField(label="Question source", choices=[
        (services.BOTH, "Both sources"),
        (MCQ.Source.LECTURE, "Lecture Content"),
        (MCQ.Source.PAST_PAPER, "Past Paper"),
    ])
    count = forms.IntegerField(
        label="Number of questions", min_value=1, max_value=services.MAX_QUESTIONS, initial=5,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )

    def __init__(self, *args, student, **kwargs):
        super().__init__(*args, **kwargs)
        courses = services.available_courses(student)
        self.fields["course"].queryset = courses
        # Only use an authorized course to populate the lecture selectors.
        requested = self.data.get("course") if self.is_bound else self.initial.get("course")
        self.selected_course = next(
            (course for course in courses if str(course.pk) == str(requested)), None,
        )
        if not self.is_bound and self.selected_course is None:
            self.selected_course = next(iter(courses), None)
            self.initial["course"] = self.selected_course
        choices = []
        if self.selected_course:
            lectures = self.selected_course.lectures.values_list("number", "title")
            choices = [(n, f"{n} · {title}") for n, title in lectures]
        for name in ("lecture_start", "lecture_end"):
            self.fields[name].choices = [("", "Choose a lecture"), *choices]
        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs["class"] = "form-select"

    def clean(self):
        data = super().clean()
        scope = data.get("scope")
        start, end = data.get("lecture_start"), data.get("lecture_end")
        if scope == "course":
            data["lecture_start"] = data["lecture_end"] = None
        elif scope in ("single", "range"):
            if not start:
                self.add_error("lecture_start", "Choose a lecture.")
            if scope == "single":
                data["lecture_end"] = start
            elif not end:
                self.add_error("lecture_end", "Choose the last lecture.")
            elif start and end < start:
                self.add_error("lecture_end", "The last lecture cannot precede the first.")
        return data

    def selection(self):
        return {name: self.cleaned_data[name] for name in (
            "course", "source", "lecture_start", "lecture_end",
        )}


class AnswerForm(forms.Form):
    question_id = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    selected_answer = forms.ChoiceField(widget=forms.RadioSelect)

    def __init__(self, *args, question, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["question_id"] = question.pk
        self.fields["selected_answer"].choices = question.options
