from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Lecture, Topic
from apps.courses.validators import is_english


class LectureLanguageTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = make_account("teacher", Role.TEACHER)
        cls.course = Course.objects.create(code="CS101", title="Programming", created_by=cls.teacher)
        cls.lecture = Lecture.objects.create(course=cls.course, number=1, title="Functions")

    def setUp(self):
        self.client.force_login(self.teacher)

    def test_mixed_language_lecture_edit_preserves_saved_text(self):
        url = reverse("courses:lecture_edit", args=[self.course.pk, self.lecture.pk])
        for description in (
            "Functions accept arguments. यह एक उदाहरण है।",
            "A function has a name. এটি একটি উদাহরণ।",
            "A function has a name. Esta es una explicación en español.",
            "Functions kaise kaam karte hain?",
        ):
            with self.subTest(description=description):
                response = self.client.post(url, {
                    "number": 1, "title": "New title", "description": description,
                })
                self.assertFormError(response.context["form"], "description", "Please write this in English only.")
        self.lecture.refresh_from_db()
        self.assertEqual(self.lecture.title, "Functions")
        self.assertEqual(self.lecture.description, "")

    def test_topic_fields_checked_independently(self):
        url = reverse("courses:topic_create", args=[self.course.pk, self.lecture.pk])
        response = self.client.post(url, {
            "sequence": 1, "title": "Class ও Object", "description": "उदाहरण",
        })
        self.assertEqual(set(response.context["form"].errors), {"title", "description"})
        self.assertFalse(Topic.objects.exists())

    def test_english_notes_allow_code_and_math(self):
        url = reverse("courses:lecture_create", args=[self.course.pk])
        description = "The circumference is 2πr.\nint main() { return 0; }"
        response = self.client.post(url, {
            "number": 2, "title": "Calculations in C++", "description": description,
        })
        self.assertRedirects(response, reverse("courses:course_detail", args=[self.course.pk]))
        self.assertEqual(self.course.lectures.get(number=2).description, description)

    def test_cs_notation_is_not_classified_as_prose(self):
        for text in (
            "0x22F220 + 0x04 = 0x22F224", "0xDEAD'BEEFULL", "0x1.fp+3", "0b1010",
            "22f220₁₆", "ffh", "ABCD_16", "a1B2c3", "deadbeef",
            "ASCII NUL", r"Null terminator ('\0')", r"'\xFF'", "char name[] = “Adeel”;",
            "int array[1000] declares 1000 integers.", "std::streampos", "ios::in",
            "int add(int*); add(&x);", "std::cout << std::hex << *ptr;", "RAND_MAX",
            "α ≤ β && x != 0", "O(n²)", "πr²", "A → B", "a[i] ^= 0xFF;",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_english(text))
