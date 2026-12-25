from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from marketing.models import Attribution, Conversion

from .access import has_paid_access
from .models import BillingAccount, WebhookReceipt


@override_settings(
    BILLING_DEMO_ENABLED=True, DEFAULT_CURRENCY="GBP", STRIPE_LIVE_MODE=False,
    STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="", STRIPE_PRICE_ID="", STRIPE_PRICES={},
)
class DemoTests(TestCase):
    def setUp(self):
        self.plans = reverse("billing:plans")
        self.demo = reverse("billing:demo")
        self.payment = {"action": "simulate", "currency": "GBP"}

    def test_guest_can_compare_prices_cancel_simulate_and_retry(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(self.demo, self.payment).status_code, 403)
        for code, price in (("GBP", "£9.99"), ("USD", "US$12.99"), ("EUR", "€11.99")):
            with self.subTest(currency=code):
                query = f"?currency={code}"
                plans = client.get(self.plans + query)
                self.assertContains(plans, "Dial-up Pro")
                self.assertContains(plans, f'href="{self.demo}{query}">Try checkout')
                review = client.get(self.demo + query)
                self.assertContains(review, f'href="{self.plans}{query}">Cancel')
                self.assertContains(review, f'href="{query}" aria-current="true"')
                self.assertContains(review, f'name="currency" value="{code}"')
                self.assertContains(review, "Simulate payment")
                result = client.post(self.demo, {
                    "action": "simulate", "currency": code,
                    "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
                })
                self.assertContains(result, "Payment simulated")
                self.assertContains(result, f'href="{self.demo}{query}">Try again')
                self.assertContains(result, f'href="{self.plans}{query}">Back to plans')
                for page in (plans, review, result):
                    self.assertContains(page, price)
                    self.assertIn("no-store", page["Cache-Control"])

    @patch("billing.services.stripe_api")
    def test_no_stripe_access_or_business_events(self, api):
        user = get_user_model().objects.create_user(username="guest")
        self.client.force_login(user)
        self.assertContains(self.client.post(self.demo, self.payment), "Payment simulated")
        self.assertNotContains(self.client.get(self.demo, self.payment), "Payment simulated")
        self.assertFalse(has_paid_access(user))
        for model in (BillingAccount, WebhookReceipt, Attribution, Conversion):
            self.assertFalse(model.objects.exists())
        api.assert_not_called()

    def test_defaults_to_preferred_currency_without_changing_preferences(self):
        session = self.client.session
        session["region_currency"] = "EUR"
        session.save()
        self.assertContains(self.client.get(self.plans), f'{self.demo}?currency=EUR')
        self.assertContains(self.client.get(self.demo), "Monthly total (EUR)")
        self.client.post(self.demo, self.payment)
        self.assertEqual(self.client.session["region_currency"], "EUR")
        with self.settings(DEFAULT_CURRENCY="CAD"):
            self.assertContains(Client().get(self.demo), "Monthly total (GBP)")

    def test_rejects_unknown_or_ambiguous_input(self):
        for url in (self.demo, self.plans):
            for query in ("?currency=", "?currency=JPY", "?currency=USD&currency=GBP"):
                self.assertEqual(self.client.get(url + query).status_code, 400)
        for payload in (
            {"action": "simulate"}, {"currency": "GBP"},
            {**self.payment, "action": "charge"}, {**self.payment, "currency": "CAD"},
            {**self.payment, "currency": ["GBP", "EUR"]}, {**self.payment, "amount": "1"},
        ):
            self.assertEqual(self.client.post(self.demo, payload).status_code, 400)
        self.assertEqual(self.client.post(self.demo + "?currency=USD", self.payment).status_code, 400)
        self.assertEqual(self.client.put(self.demo).status_code, 405)

    def test_demo_hidden_if_disabled_or_any_stripe_setting_present(self):
        for overrides in (
            {"BILLING_DEMO_ENABLED": False}, {"STRIPE_LIVE_MODE": True},
            {"STRIPE_SECRET_KEY": "sk_test_example"}, {"STRIPE_WEBHOOK_SECRET": "whsec_x"},
            {"STRIPE_PRICE_ID": "price_x"}, {"STRIPE_PRICES": {"GBP": "price_x"}},
        ):
            with self.subTest(overrides=overrides), self.settings(**overrides):
                self.assertNotContains(self.client.get(self.plans), "Try checkout")
                self.assertEqual(self.client.get(self.demo).status_code, 404)
                self.assertEqual(self.client.post(self.demo, self.payment).status_code, 404)

    @override_settings(
        STRIPE_SECRET_KEY="sk_test_example", STRIPE_WEBHOOK_SECRET="whsec_x",
        STRIPE_PRICES={"GBP": "price_x"},
    )
    def test_stripe_test_mode_never_advertises_sample_prices(self):
        plans = self.client.get(self.plans + "?currency=GBP")
        self.assertContains(plans, "Sign in to upgrade")
        self.assertNotContains(plans, "£9.99")
        self.assertNotContains(plans, "Try checkout")
        self.assertEqual(self.client.get(self.demo).status_code, 404)
