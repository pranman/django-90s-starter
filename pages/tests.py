from datetime import timedelta
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.views.defaults import server_error

from billing.models import BillingAccount

from .models import SavedPick


class ErrorPageTests(SimpleTestCase):
    def test_server_error_without_request_context_has_working_fallbacks(self):
        response = server_error(RequestFactory().get("/"))
        self.assertContains(response, ">Home</a>", status_code=500)
        self.assertNotContains(response, 'class="region-selector"', status_code=500)
        self.assertNotContains(response, 'id="cookie-dialog"', status_code=500)
        self.assertContains(response, reverse("privacy:preferences"), status_code=500)


class PageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(
            username="owner", email="owner@example.test"
        )
        cls.other = get_user_model().objects.create_user(
            username="other", email="other@example.test"
        )
        for user in [cls.owner, cls.other]:
            EmailAddress.objects.create(
                user=user, email=user.email, verified=True, primary=True
            )

    @override_settings(SITE_NAME="Tape Club")
    def test_anonymous_home_has_no_queries_or_external_requests(self):
        with (
            patch("requests.sessions.Session.request", side_effect=AssertionError),
            self.assertNumQueries(0),
        ):
            response = self.client.get(reverse("home"))
        self.assertContains(response, "Tape Club")
        self.assertContains(response, "Hello,")
        self.assertContains(response, reverse("accounts:signup"))
        self.assertLess(len(response.content), 32_768)
        self.assertNotContains(response, "https://cdn.")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])

    def test_guest_cannot_save_export_or_view_private_workspace(self):
        for path in [
            reverse("workspace"),
            reverse("pro"),
            reverse("export"),
            reverse("save", args=["bath"]),
        ]:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.url.startswith(reverse("accounts:login")))

    def test_save_is_an_idempotent_csrf_protected_post(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        url = reverse("save", args=["bath"])
        self.assertEqual(client.get(url).status_code, 405)
        self.assertEqual(client.post(url).status_code, 403)
        client.get(reverse("home"))
        for _ in range(2):
            response = client.post(
                url, HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
            )
            self.assertRedirects(response, reverse("workspace"))
        self.assertEqual(SavedPick.objects.count(), 1)

    def test_picks_are_scoped_to_their_owner(self):
        SavedPick.objects.create(user=self.other, key="bath")
        self.client.force_login(self.owner)
        self.assertNotContains(self.client.get(reverse("workspace")), "Bristol to Bath")
        self.client.post(reverse("remove", args=["bath"]))
        self.assertTrue(SavedPick.objects.filter(user=self.other, key="bath").exists())
        self.assertEqual(
            self.client.post(reverse("save", args=["missing"])).status_code, 404
        )

    @override_settings(
        STRIPE_SECRET_KEY="sk_test_sample",
        STRIPE_WEBHOOK_SECRET="whsec_sample",
        STRIPE_LIVE_MODE=False,
        STRIPE_PRICE_ID="price_pro",
        STRIPE_PRICES={"GBP": "price_pro"},
    )
    def test_export_rechecks_entitlement_and_excludes_other_users(self):
        SavedPick.objects.create(user=self.owner, key="york")
        SavedPick.objects.create(user=self.other, key="dummy")
        self.client.force_login(self.owner)
        url = reverse("export")
        self.assertRedirects(
            self.client.post(url),
            reverse("billing:plans"),
            fetch_redirect_response=False,
        )
        account = BillingAccount.objects.create(
            user=self.owner,
            customer_id="cus_sample",
            live=False,
            status="active",
            price_id="price_pro",
            paid_until=timezone.now() + timedelta(days=2),
        )
        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url)
        self.assertEqual([p["key"] for p in response.json()["picks"]], ["york"])
        self.assertIn("no-store", response["Cache-Control"])
        account.status = "canceled"
        account.save()
        self.assertRedirects(
            self.client.post(url),
            reverse("billing:plans"),
            fetch_redirect_response=False,
        )
        self.assertRedirects(
            self.client.get(reverse("pro")),
            reverse("billing:plans"),
            fetch_redirect_response=False,
        )
