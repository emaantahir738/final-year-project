from django.db import IntegrityError, transaction

from .support import AccountTestCase, Role, UserProfile, make_account


class ProfileModelTests(AccountTestCase):
    def test_default_timestamps_one_to_one_and_cascade(self):
        user = make_account("learner")
        profile = UserProfile.objects.create(user=user)
        self.assertEqual(profile.role, Role.STUDENT)
        self.assertIsNotNone(profile.created_at)
        self.assertIsNotNone(profile.updated_at)
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserProfile.objects.create(user=user, role=Role.TEACHER)
        user.delete()
        self.assertFalse(UserProfile.objects.filter(pk=profile.pk).exists())

    def test_unknown_role_rejected_by_database(self):
        user = make_account("learner")
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserProfile.objects.create(user=user, role="ADMIN")
