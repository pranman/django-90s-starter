import re
import time
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
from allauth.account.models import EmailAddress
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from newsletter.mail import DeliveryError


@override_settings(
    SITE_URL="https://accounts.example.org",
    SITE_NAME="Moon Club",
    ALLAUTH_TRUSTED_PROXY_COUNT=0,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                        "LOCATION": "account-tests"}},
)
class AccountTests(TestCase):
    email = "reader@example.org"
    password = "sunlit test code 84901"

    def setUp(self):
        cache.clear()

    def member(self):
        user = get_user_model().objects.create_user(
            username="reader", email=self.email, password=self.password
        )
        EmailAddress.objects.create(user=user, email=self.email, primary=True, verified=True)
        return user

    def signup(self):
        return self.client.post(
            reverse("accounts:signup"),
            {"email": self.email, "password1": self.password, "password2": self.password},
        )

    def login(self, **extra):
        return self.client.post(
            reverse("accounts:login"),
            {"login": self.email, "password": self.password, **extra},
        )

    def mail_path(self):
        message = mail.outbox[-1]
        self.assertIn("Moon Club", message.subject)
        self.assertNotIn("testserver", message.body)
        url = re.search(r"https://accounts\.example\.org/accounts/\S+", message.body)
        self.assertIsNotNone(url)
        return urlsplit(url.group()).path

    def test_signup_confirmation_requires_post_and_signed_in_session_requires_verification(self):
        self.assertRedirects(self.signup(), reverse("account_email_verification_sent"))
        path = self.mail_path()
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertRedirects(self.login(), reverse("account_email_verification_sent"))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertContains(self.client.get(path), "Verify your email")
        self.assertFalse(EmailAddress.objects.get().verified)
        self.assertEqual(Client(enforce_csrf_checks=True).post(path).status_code, 403)
        self.assertEqual(self.client.post(path).status_code, 302)
        self.assertTrue(EmailAddress.objects.get().verified)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertRedirects(self.login(), reverse("workspace"), fetch_redirect_response=False)

    def test_duplicate_signup_has_same_redirect(self):
        self.member()
        self.assertRedirects(self.signup(), reverse("account_email_verification_sent"))
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.mail_path(), reverse("account_reset_password"))

    @override_settings(
        DEBUG=False, EMAIL_BACKEND="newsletter.mail.ResendBackend", RESEND_API_KEY="dummy-key",
    )
    @patch("newsletter.mail.requests.post")
    def test_signup_timeout_keeps_verification_mandatory_and_allows_later_retry(self, post):
        post.side_effect = requests.Timeout("sensitive provider details")
        with self.assertLogs("accounts.adapter", level="ERROR") as logs:
            response = self.signup()
        self.assertRedirects(response, reverse("account_email_verification_sent"))
        self.assertContains(self.client.get(response.url), "sign in again")
        self.assertFalse(EmailAddress.objects.get().verified)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertNotIn(self.email, str(logs.output))
        self.assertNotIn("sensitive provider details", str(logs.output))
        post.assert_called_once()
        post.side_effect = None
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"id": "test-id"}
        with patch("time.time", return_value=time.time() + 181):
            self.assertRedirects(self.login(), reverse("account_email_verification_sent"))
        self.assertEqual(post.call_count, 2)
        self.assertIn("/accounts/confirm-email/", post.call_args.kwargs["json"]["text"])
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_failed_signup_and_reset_do_not_expose_account_status_or_provider_errors(self):
        self.member()
        error = DeliveryError("private provider response including " + self.email)
        with (
            self.settings(EMAIL_BACKEND="newsletter.mail.ResendBackend"),
            patch("newsletter.mail.send_one", side_effect=error) as send,
            self.assertLogs("accounts.adapter", level="ERROR") as logs,
        ):
            self.assertRedirects(self.signup(), reverse("account_email_verification_sent"))
            for address in (self.email, "unknown@example.org"):
                response = self.client.post(reverse("account_reset_password"), {"email": address})
                self.assertRedirects(response, reverse("account_reset_password_done"))
                page = self.client.get(response.url)
                self.assertContains(page, "request another link")
                self.assertNotContains(page, address)
                self.assertNotContains(page, "private provider response")
        self.assertEqual(send.call_count, 3)
        self.assertNotIn(self.email, str(logs.output))
        self.assertNotIn("private provider response", str(logs.output))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(get_user_model().objects.count(), 1)
        retry = self.client.post(reverse("account_reset_password"), {"email": self.email})
        self.assertRedirects(retry, reverse("account_reset_password_done"))
        self.assertIn("/password/reset/key/", self.mail_path())

    def test_local_destination_preserved_and_external_ignored(self):
        self.member()
        profile = reverse("accounts:profile")
        self.assertRedirects(self.login(next=profile), profile)
        self.client.logout()
        self.assertRedirects(self.login(next="//elsewhere.example/"),
                             reverse("workspace"), fetch_redirect_response=False)

    def test_logout_requires_post_and_csrf(self):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.member())
        logout = reverse("accounts:logout")
        self.assertContains(self.client.get(logout), "Sign out?")
        self.assertEqual(self.client.post(logout).status_code, 403)
        self.assertIn(SESSION_KEY, self.client.session)
        response = self.client.post(
            logout, {"csrfmiddlewaretoken": self.client.cookies["csrftoken"].value}
        )
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_profile_only_updates_names(self):
        member = self.member()
        profile = reverse("accounts:profile")
        self.assertEqual(self.client.get(profile).status_code, 302)
        self.client.force_login(member)
        response = self.client.post(
            profile, {"email": "other@example.org", "is_staff": True, "first_name": "June"}
        )
        self.assertRedirects(response, profile)
        member.refresh_from_db()
        self.assertEqual(member.first_name, "June")
        self.assertEqual(member.email, self.email)
        self.assertFalse(member.is_staff)

    def test_password_change_retains_current_session_only(self):
        member = self.member()
        self.client.force_login(member)
        other = Client()
        other.force_login(member)
        password = "updated test value 30728"
        response = self.client.post(reverse("account_change_password"), {
            "oldpassword": self.password, "password1": password, "password2": password
        })
        self.assertRedirects(response, reverse("accounts:profile"))
        self.assertEqual(other.get(reverse("accounts:profile")).status_code, 302)
        self.assertEqual(mail.outbox[-1].to, [self.email])

    def test_reset_is_generic_and_link_is_single_use(self):
        member = self.member()
        for email in ("unknown@example.org", self.email):
            response = self.client.post(reverse("account_reset_password"), {"email": email})
            self.assertRedirects(response, reverse("account_reset_password_done"))
        path = self.mail_path()
        form_path = self.client.get(path).url
        self.assertContains(self.client.get(form_path), "Choose a new password")
        password = "reset test value 849210"
        response = self.client.post(form_path, {"password1": password, "password2": password})
        self.assertRedirects(response, reverse("account_reset_password_from_key_done"))
        member.refresh_from_db()
        self.assertTrue(member.check_password(password))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertContains(self.client.get(path), "Link unavailable")

    def test_email_change_requires_verification_before_recovery(self):
        member = self.member()
        self.login()
        new = "new@example.org"
        response = self.client.post(reverse("account_email"), {"email": new, "action_add": ""})
        self.assertEqual(urlsplit(response.url).path, reverse("account_reauthenticate"))
        self.assertContains(self.client.get(response.url), "Confirm your password")
        response = self.client.post(response.url, {"password": self.password})
        self.assertRedirects(response, reverse("account_email"))
        confirmation = self.mail_path()
        member.refresh_from_db()
        self.assertEqual(member.email, self.email)
        Client().post(reverse("account_reset_password"), {"email": new})
        self.assertNotIn("/password/reset/key/", mail.outbox[-1].body)
        self.client.post(confirmation)
        member.refresh_from_db()
        self.assertEqual(member.email, new)
        self.assertEqual(EmailAddress.objects.get(user=member, verified=True).email, new)

    @override_settings(ACCOUNT_RATE_LIMITS={"login": "1/m/ip", "signup": "1/m/ip",
                                           "reset_password": "1/m/ip"})
    def test_auth_rate_limits_ignore_untrusted_forwarded_addresses(self):
        for name in ("accounts:signup", "accounts:login", "account_reset_password"):
            # Keep allauth and Django's cache in the same minute even on slow CI hosts.
            with self.subTest(route=name), patch("time.time", return_value=time.time()):
                data = {"email": self.email}
                first = self.client.post(reverse(name), data)
                self.assertIn(first.status_code, (200, 302))
                response = self.client.post(
                    reverse(name), data, HTTP_X_FORWARDED_FOR="192.0.2.10"
                )
                self.assertContains(response, "Too many requests", status_code=429)
