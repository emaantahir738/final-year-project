from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document


class StudentLectureTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = make_account("teacher", Role.TEACHER)
        cls.student = make_account("student", Role.STUDENT)
        cls.course = Course.objects.create(code="CS1", title="Computing", created_by=cls.teacher)
        cls.course.students.add(cls.student)
        cls.lecture = cls.course.lectures.create(
            number=5, title="Sorting", is_verified=True, description="## Overview\n\nSorting notes",
            solved_examples=[{
                "paper": "Midterm", "page": 2, "question": "Sort 3, 1", "steps": ["Swap the values"],
                "answer": "1, 3",
            }],
        )
        cls.index = reverse("courses:student_lectures", args=[cls.course.pk])
        cls.detail = reverse("courses:student_lecture", args=[cls.course.pk, cls.lecture.pk])

    def setUp(self):
        self.client.force_login(self.student)

    def test_full_list_is_ordered_and_links_to_lecture_pages(self):
        for n in reversed(range(6, 30)):
            self.course.lectures.create(number=n, title=f"Lesson {n}", is_verified=True)
        page = self.client.get(self.index)
        self.assertContains(page, 'class="lecture-row ', count=25)
        self.assertContains(page, f'href="{self.detail}"')
        self.assertContains(page, "Lesson 29")
        self.assertNotContains(page, "Sorting notes")
        self.assertEqual([item.number for item in page.context["lectures"]], list(range(5, 30)))
        self.assertNotContains(page, "Pagination")

    def test_reader_shows_content_then_solutions_without_repeating_topics_or_slides(self):
        topic = self.lecture.topics.create(title="Ordering", description="Compare two values", is_verified=True)
        doc = self.course.documents.create(
            document_type="pptx", uploaded_by=self.teacher, status=Document.Status.READY, file_size=1,
            original_filename="Sorting.pptx", file_hash="a" * 64, total_pages=1,
            approved_by=self.teacher, approved_at=timezone.now(),
        )
        deck = self.lecture.presentations.create(document=doc, total_slides=1)
        deck.slides.create(slide_number=1, extracted_text="Swap adjacent items")
        self.lecture.merge_notes("## Overview\n\nCompare two values. Swap adjacent items.", [topic], doc.pk)
        self.lecture.save()
        page = self.client.get(self.detail)
        for text in ["Overview", "Solved past exam questions", "Sort 3, 1", "Swap the values", "1, 3", "All Lectures"]:
            self.assertContains(page, text)
        self.assertContains(page, "Compare two values", count=1)
        self.assertContains(page, "Swap adjacent items", count=1)
        self.assertLess(page.content.index(b"Swap adjacent items"), page.content.index(b'id="examples"'))
        for text in ["Topics", "Slides", "#topics", "#slides", "Ordering", "Sorting.pptx", "Slide 1",
                     "Download PowerPoint", "Edit Lecture", "Add Topic"]:
            self.assertNotContains(page, text)
        self.assertContains(page, "disabled", count=2)

    def test_navigation_uses_verified_neighbors_even_with_numbering_gaps(self):
        first = self.course.lectures.create(number=1, title="Introduction", is_verified=True)
        draft = self.course.lectures.create(number=3, title="Private draft")
        last = self.course.lectures.create(number=12, title="Summary", is_verified=True)
        first_url = reverse("courses:student_lecture", args=[self.course.pk, first.pk])
        last_url = reverse("courses:student_lecture", args=[self.course.pk, last.pk])
        page = self.client.get(self.detail)
        self.assertContains(page, f'rel="prev" href="{first_url}"')
        self.assertContains(page, f'rel="next" href="{last_url}"')
        self.assertContains(self.client.get(first_url), "disabled>&larr; Previous Lecture")
        self.assertContains(self.client.get(last_url), "disabled>Next Lecture")
        self.assertNotContains(self.client.get(self.index), draft.title)
        self.assertContains(self.client.get(reverse("courses:my_courses")), "3 lectures")
        draft_url = reverse("courses:student_lecture", args=[self.course.pk, draft.pk])
        self.assertEqual(self.client.get(draft_url, HTTP_ACCEPT="application/json").status_code, 404)

    def test_pages_require_active_enrollment_and_matching_course(self):
        other = Course.objects.create(code="CS2", title="Networks", created_by=self.teacher)
        other_index = reverse("courses:student_lectures", args=[other.pk])
        self.assertEqual(self.client.get(other_index, HTTP_ACCEPT="application/json").status_code, 404)
        other.students.add(self.student)
        self.assertContains(self.client.get(other_index), "No lectures available yet")
        mismatch = reverse("courses:student_lecture", args=[other.pk, self.lecture.pk])
        self.assertEqual(self.client.get(mismatch, HTTP_ACCEPT="application/json").status_code, 404)
        self.course.enrollments.update(status="INACTIVE")
        for url in [self.index, self.detail]:
            self.assertEqual(self.client.get(url, HTTP_ACCEPT="application/json").status_code, 404)
        self.course.enrollments.update(status="ACTIVE")
        self.course.is_active = False
        self.course.save()
        for url in [self.index, self.detail]:
            self.assertEqual(self.client.get(url, HTTP_ACCEPT="application/json").status_code, 404)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(self.detail).status_code, 403)
