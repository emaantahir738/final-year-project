from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course


class UploadLinkTests(AccountTestCase):
    def setUp(self):
        owner = make_account("owner", Role.TEACHER)
        self.client.force_login(owner)
        self.course = Course.objects.create(code="CS", title="Computing", created_by=owner)
        self.url = reverse("courses:document_upload", args=[self.course.pk])

    def test_both_pages_submit_to_the_same_post_only_endpoint(self):
        detail = reverse("courses:course_detail", args=[self.course.pk])
        submit = reverse("courses:upload_handout", args=[self.course.pk])
        for url in (detail, self.url):
            response = self.client.get(url)
            self.assertContains(response, f'action="{submit}"')
            self.assertContains(response, 'enctype="multipart/form-data"')
            self.assertContains(response, 'name="handout"')
        self.assertEqual(self.client.get(submit).status_code, 405)
        self.assertFalse(self.course.documents.exists())

    def test_upload_page_respects_course_access(self):
        self.client.force_login(make_account("other", Role.TEACHER))
        self.assertRedirects(self.client.get(self.url), reverse("accounts:teacher_dashboard"))
        self.client.force_login(make_account("student", Role.STUDENT))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.course.created_by)
        self.course.is_active = False
        self.course.save()
        self.assertEqual(self.client.get(self.url).status_code, 403)
