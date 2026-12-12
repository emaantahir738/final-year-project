from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse

from .support import AccountTestCase


@override_settings(LOGIN_ATTEMPTS=1, REGISTRATION_ATTEMPTS=1)
class LimitTests(AccountTestCase):
    @patch("apps.accounts.limits.time")
    def test_limit_expires(self, clock):
        clock.return_value = 600
        url = reverse("accounts:login")
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 429)
        clock.return_value += 300
        self.assertEqual(self.client.post(url).status_code, 200)

    def test_limits_are_scoped_and_do_not_block_reads(self):
        ip = "192.0.2.12"
        for name in ("accounts:login", "accounts:register"):
            url = reverse(name)
            self.assertEqual(self.client.post(url, REMOTE_ADDR=ip).status_code, 200)
            response = self.client.post(url, REMOTE_ADDR=ip)
            self.assertEqual(response.status_code, 429)
            self.assertGreater(int(response["Retry-After"]), 0)
            self.assertEqual(self.client.get(url, REMOTE_ADDR=ip).status_code, 200)
            self.assertEqual(self.client.post(url, REMOTE_ADDR="192.0.2.13").status_code, 200)
        self.assertEqual(self.client.post(reverse("admin:login"), REMOTE_ADDR=ip).status_code, 429)
