"""Follow the sandbox command's output through Checkout and a signed invoice, offline."""

import json
import os
import time
from io import StringIO
from unittest.mock import patch
from urllib.parse import parse_qs

import stripe
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from config.environment import stripe_prices

from .access import has_paid_access
from .models import InvoicePaid
from .test_setup_product import EUR, FAKE_KEY, GBP, PRODUCT, USD, page, response


@override_settings(
    DEFAULT_CURRENCY="GBP", BILLING_DEMO_ENABLED=True,
    STRIPE_LIVE_MODE=False, STRIPE_SECRET_KEY=FAKE_KEY, STRIPE_WEBHOOK_SECRET="whsec_example",
    STRIPE_PRICES={}, STRIPE_PRICE_ID="",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class SandboxCheckoutTests(TestCase):
    def test_provisioned_prices_follow_the_saved_currency(self):
        # Keep Stripe's actual request encoding and response parsing.
        self.http = self.enterContext(patch.object(stripe.RequestsClient, "request_with_retries"))
        prices = [{**row, "id": f"price_test{i}"} for i, row in enumerate((GBP, USD, EUR))]
        self.http.side_effect = [
            page(), page(), page(), response(PRODUCT), *map(response, prices), page(*prices),
        ]
        out = StringIO()
        with self.settings(DEBUG=True):
            call_command("setup_test_product", "--create", stdout=out)
        mapping = out.getvalue().splitlines()[-1].removeprefix("STRIPE_PRICES=")
        with patch.dict(os.environ, STRIPE_PRICES=mapping, STRIPE_PRICE_ID=""):
            configured = stripe_prices("GBP")
        with self.settings(STRIPE_PRICES=configured, STRIPE_PRICE_ID=configured["GBP"]):
            for price in prices:
                with self.subTest(currency=price["currency"]):
                    self.checkout(price)

    def checkout(self, price):
        currency = price["currency"]
        code = currency.upper()
        other = "USD" if code == "GBP" else "GBP"
        user = get_user_model().objects.create_user(
            username=currency, email=f"{currency}@example.test",
        )
        EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        client = Client()
        client.force_login(user)
        client.post(reverse("regions:select"), {"country": "GB", "currency": code})
        query = f"?currency={other}"
        self.assertEqual(client.get(reverse("billing:demo") + query).status_code, 404)
        plans = client.get(reverse("billing:plans") + query)
        self.assertContains(plans, f"Recurring subscription in {code}")
        self.assertEqual(client.session["region_currency"], code)

        customer = f"cus_{currency}"
        url = f"https://checkout.stripe.com/c/pay/cs_{currency}"
        self.http.side_effect = [
            response({"object": "customer", "id": customer, "livemode": False}),
            page(),
            response({
                "object": "checkout.session", "id": f"cs_{currency}", "livemode": False,
                "customer": customer, "currency": currency, "url": url,
            }),
        ]
        redirect = client.post(
            reverse("billing:checkout") + query, {"currency": other, "price": "price_wrong"},
        )
        self.assertRedirects(redirect, url, status_code=303, fetch_redirect_response=False)
        method, endpoint, _, body = self.http.call_args.args
        self.assertEqual((method, endpoint), ("post", "https://api.stripe.com/v1/checkout/sessions"))
        fields = parse_qs(body)
        self.assertEqual(fields["mode"], ["subscription"])
        self.assertEqual(fields["customer"], [customer])
        self.assertEqual(fields["currency"], [currency])
        self.assertEqual(fields["line_items[0][price]"], [price["id"]])
        self.assertEqual(fields["line_items[0][quantity]"], ["1"])
        self.assertEqual(fields["adaptive_pricing[enabled]"], ["false"])
        self.assertFalse(has_paid_access(user))
        self.pay_invoice(customer, price)
        self.assertTrue(has_paid_access(user))
        payment = InvoicePaid.objects.get(user=user)
        self.assertEqual((payment.currency, payment.amount_minor), (code, price["unit_amount"]))

    def pay_invoice(self, customer, price):
        currency = price["currency"]
        now = int(time.time())
        details = {"customer": customer, "currency": currency, "livemode": False}
        self.http.side_effect = [page({
            **details, "object": "subscription", "id": f"sub_{currency}", "status": "active",
            "latest_invoice": {"status": "paid"},
            "items": {"data": [{"price": price, "current_period_end": now + 3600}]},
        })]
        payload = json.dumps({
            "object": "event", "id": f"evt_{currency}", "livemode": False,
            "type": "invoice.payment_succeeded", "data": {"object": {
                **details, "object": "invoice", "id": f"in_{currency}", "status": "paid",
                "billing_reason": "subscription_create", "amount_paid": price["unit_amount"],
                "parent": {"subscription_details": {"subscription": f"sub_{currency}"}},
                "lines": {"has_more": False, "data": [
                    {"pricing": {"price_details": {"price": price["id"]}}},
                ]},
                "status_transitions": {"paid_at": now},
            }},
        })
        signature = stripe.WebhookSignature.generate_signature_header(
            payload, "whsec_example", timestamp=now,
        )
        webhook = Client(enforce_csrf_checks=True).post(
            reverse("billing:webhook"), payload, content_type="application/json",
            HTTP_STRIPE_SIGNATURE=signature,
        )
        self.assertEqual(webhook.status_code, 200)
