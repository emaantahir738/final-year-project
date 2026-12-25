from django.test import Client
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, ForumComment, ForumQuestion


class DiscussionForumTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = make_account("instructor", Role.TEACHER, first_name="Amina", last_name="Khan")
        cls.other_teacher = make_account("other-teacher", Role.TEACHER)
        cls.student = make_account("student", Role.STUDENT)
        cls.peer = make_account("classmate", Role.STUDENT)
        cls.outsider = make_account("outsider", Role.STUDENT)
        cls.course = Course.objects.create(code="CS1", title="Introduction", created_by=cls.teacher)
        cls.second = Course.objects.create(code="CS2", title="Advanced", created_by=cls.teacher)
        cls.other = Course.objects.create(code="BIO", title="Biology", created_by=cls.other_teacher)
        cls.course.students.add(cls.student, cls.peer)
        cls.other.students.add(cls.student)
        cls.forum = reverse("courses:discussion_forum")
        cls.url = f"{cls.forum}?course={cls.course.pk}"

    def test_dashboard_links_and_course_dropdown_are_role_scoped(self):
        for user, dashboard, courses, hidden in [
            (self.student, "student_dashboard", [self.other, self.course], self.second),
            (self.teacher, "teacher_dashboard", [self.course, self.second], self.other),
        ]:
            self.client.force_login(user)
            home = self.client.get(reverse("accounts:" + dashboard))
            self.assertContains(home, f'href="{self.forum}">Discussion Forum</a>', count=1)
            self.assertNotContains(home, "Ask a Question")
            page = self.client.get(self.forum)
            self.assertContains(page, "<select")
            self.assertEqual(page.context["courses"], courses)
            self.assertNotContains(page, hidden.title)
            self.assertContains(page, "Post question", count=int(user == self.student))
            self.assertEqual(self.client.get(self.forum, {"course": hidden.pk}, HTTP_ACCEPT="application/json").status_code, 404)

    def test_students_and_teacher_comment_on_the_original_question(self):
        self.client.force_login(self.student)
        page = self.client.post(self.url, {
            "action": "question", "body": "  How do I sort a list?  ", "author": self.peer.pk,
        }, follow=True)
        post = self.course.forum_questions.get()
        self.assertEqual(post.author, self.student)
        self.assertContains(page, "How do I sort a list?")
        for author, text in [(self.teacher, "Use sorted()."), (self.peer, "Does that make a copy?")]:
            self.client.force_login(author)
            page = self.client.post(self.url, {
                "action": "comment", "question": post.pk, "body": text,
            }, follow=True)
            self.assertContains(page, text)
            self.assertContains(page, "Post comment", count=1)
        self.assertEqual(list(post.comments.values_list("author_id", flat=True)), [self.teacher.pk, self.peer.pk])
        self.assertContains(page, "Amina Khan")
        self.assertContains(page, ">Teacher</span>")
        self.assertNotContains(page, self.teacher.email)
        self.assertNotContains(page, "Reply")
        self.assertEqual(self.client.post(self.url, {"action": "reply", "body": "Nested"}).status_code, 400)
        self.assertEqual(post.comments.count(), 2)
        self.client.force_login(self.student)
        self.assertNotContains(self.client.get(self.forum, {"course": self.other.pk}), post.body)

    def test_access_rechecked_for_questions_and_comments(self):
        post = self.course.forum_questions.create(author=self.student, body="Private question")
        ask = {"action": "question", "body": "Another question"}
        comment = {"action": "comment", "question": post.pk, "body": "A comment"}
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.post(self.url, ask).status_code, 403)
        self.assertEqual(self.client.post(f"{self.forum}?course={self.second.pk}", comment).status_code, 404)
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(f"{self.forum}?course={self.other.pk}", comment).status_code, 404)
        self.course.enrollments.filter(student=self.student).update(status="INACTIVE")
        for user in (self.student, self.outsider, self.other_teacher):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url, HTTP_ACCEPT="application/json").status_code, 404)
            for data in (ask, comment):
                self.assertEqual(self.client.post(self.url, data).status_code, 404)
        self.assertEqual(ForumQuestion.objects.count(), 1)
        self.assertFalse(ForumComment.objects.exists())

    def test_authors_can_edit_questions_and_comments_in_place(self):
        post = self.course.forum_questions.create(author=self.student, body="Original question")
        answer = post.comments.create(author=self.teacher, body="Original answer")
        note = post.comments.create(author=self.peer, body="Original note")
        for message, kind in [(post, "question"), (answer, "comment"), (note, "comment")]:
            self.client.force_login(message.author)
            target = f"{kind}-{message.pk}"
            url = f"{self.url}&page=1&edit={target}"
            page = self.client.get(self.url)
            self.assertContains(page, ">Edit</a>", count=1)
            self.assertContains(page, f"edit={target}#{target}")
            edit = self.client.get(url)
            self.assertEqual(edit.context["edit_form"]["body"].value(), message.body)
            self.assertContains(edit, "Cancel")
            created = message.created_at
            updated = message.body.replace("Original", "Revised")
            saved = self.client.post(url, {"body": updated})
            self.assertRedirects(saved, f"{self.url}&page=1#{target}")
            message.refresh_from_db()
            self.assertEqual(message.body, updated)
            self.assertEqual(message.created_at, created)
            self.assertIsNotNone(message.edited_at)
        self.assertEqual(self.course.forum_questions.count(), 1)
        self.assertEqual(list(post.comments.all()), [answer, note])
        for user in (self.student, self.teacher, self.peer):
            self.client.force_login(user)
            page = self.client.get(self.url)
            self.assertContains(page, ">Edited</span>", count=3)
            for message in (post, answer, note):
                self.assertContains(page, message.body)

    def test_edit_rejects_other_authors_wrong_courses_and_revoked_access(self):
        post = self.course.forum_questions.create(author=self.student, body="Original question")
        answer = post.comments.create(author=self.teacher, body="Teacher comment")
        question_url = f"{self.url}&edit=question-{post.pk}"
        comment_url = f"{self.url}&edit=comment-{answer.pk}"
        for user, url in [
            (self.peer, question_url), (self.teacher, question_url),
            (self.student, comment_url), (self.peer, comment_url),
            (self.student, f"{self.forum}?course={self.other.pk}&edit=question-{post.pk}"),
            (self.teacher, f"{self.forum}?course={self.second.pk}&edit=comment-{answer.pk}"),
        ]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(url, HTTP_ACCEPT="application/json").status_code, 404)
            self.assertEqual(self.client.post(url, {"body": "Unauthorized"}).status_code, 404)
        self.client.force_login(self.student)
        self.course.enrollments.filter(student=self.student).update(status="INACTIVE")
        self.assertEqual(self.client.post(question_url, {"body": "Unauthorized"}).status_code, 404)
        self.client.force_login(self.teacher)
        self.course.is_active = False
        self.course.save()
        self.assertNotContains(self.client.get(self.url), ">Edit</a>")
        self.assertEqual(self.client.post(comment_url, {"body": "Unauthorized"}).status_code, 403)
        post.refresh_from_db()
        answer.refresh_from_db()
        self.assertEqual(post.body, "Original question")
        self.assertEqual(answer.body, "Teacher comment")

    def test_edit_validates_body_and_only_marks_changed_messages(self):
        self.client.force_login(self.student)
        post = self.course.forum_questions.create(author=self.student, body="Original")
        url = f"{self.url}&edit=question-{post.pk}"
        for body in [" ", "@someone", "#tag", "a" * 4001]:
            page = self.client.post(url, {"body": body})
            self.assertContains(page, "errorlist", count=1)
            self.assertContains(page, "Save changes")
        post.refresh_from_db()
        self.assertEqual(post.body, "Original")
        self.client.post(url, {"body": post.body})
        post.refresh_from_db()
        self.assertIsNone(post.edited_at)

    def test_archived_course_read_only_for_owner_and_hidden_from_students(self):
        post = self.course.forum_questions.create(author=self.student, body="Earlier question")
        self.course.is_active = False
        self.course.save()
        self.client.force_login(self.peer)
        self.assertNotContains(self.client.get(self.forum), self.course.title)
        self.client.force_login(self.teacher)
        page = self.client.get(self.url)
        self.assertContains(page, post.body)
        self.assertContains(page, "read-only")
        self.assertNotContains(page, "Post comment")
        response = self.client.post(self.url, {"action": "comment", "question": post.pk, "body": "No"})
        self.assertEqual(response.status_code, 403)

    def test_plain_text_validation_and_errors_on_the_correct_question(self):
        self.client.force_login(self.student)
        for body in ["  ", "x" * 4001, "@classmate", "See #topic"]:
            self.assertContains(self.client.post(self.url, {"action": "question", "body": body}), "errorlist")
        self.assertFalse(ForumQuestion.objects.exists())
        post = self.course.forum_questions.create(author=self.student, body="How does C# work?")
        page = self.client.post(self.url, {"action": "comment", "question": post.pk, "body": "@student Hi"})
        self.assertContains(page, "remove mentions and tags", count=1)
        self.assertFalse(post.comments.exists())
        page = self.client.post(self.url, {
            "action": "comment", "question": post.pk, "body": "<script>test</script>",
        }, follow=True)
        self.assertContains(page, "&lt;script&gt;test&lt;/script&gt;")

    def test_login_empty_state_and_csrf(self):
        self.assertRedirects(self.client.get(self.forum), reverse("accounts:login") + "?next=" + self.forum)
        self.client.force_login(make_account("legacy"))
        self.assertEqual(self.client.get(self.forum).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertContains(self.client.get(self.forum), "Join a course")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student)
        self.assertEqual(client.post(self.url, {"action": "question", "body": "Question"}).status_code, 403)

    def test_comment_returns_to_selected_course_and_page(self):
        self.client.force_login(self.student)
        oldest = self.course.forum_questions.create(author=self.peer, body="Oldest question")
        for index in range(10):
            self.course.forum_questions.create(author=self.peer, body=f"New question {index}")
        first_page = self.client.get(self.url)
        self.assertNotContains(first_page, oldest.body)
        self.assertContains(first_page, f"?course={self.course.pk}&amp;page=2")
        page = self.client.post(self.url + "&page=2", {
            "action": "comment", "question": oldest.pk, "body": "On the second page",
        }, follow=True)
        self.assertContains(page, oldest.body)
        self.assertContains(page, "On the second page")
        self.assertEqual(page.context["course"], self.course)
