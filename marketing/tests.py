import json
import re
from datetime import timedelta
from hashlib import sha256
from io import StringIO
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import requests
import stripe
from allauth.account.models import EmailAddress
from allauth.account.signals import email_confirmed
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from billing.access import has_paid_access
from billing.models import BillingAccount, InvoicePaid
from billing.signals import checkout_ready, invoice_paid
from privacy import services as consent
from privacy.models import ConsentReceipt

from .delivery import MAX_ATTEMPTS, deliver, prune
from .events import _value
from .models import Attribution, Conversion
from .privacy import erase_for_user


@override_settings(
    SITE_URL="https://app.example.org",
    ALLAUTH_TRUSTED_PROXY_COUNT=0,
    ADVERTISING_ENABLED=True, GOOGLE_ADS_ENABLED=True, META_CAPI_ENABLED=True,
    TRACK_SUBSCRIPTION_RENEWALS=False,
    GOOGLE_ADS_CUSTOMER_ID="1234567890", GOOGLE_ADS_LOGIN_CUSTOMER_ID="9999999999",
    GOOGLE_ADS_SIGNUP_ACTION_ID="123", GOOGLE_ADS_PURCHASE_ACTION_ID="456",
    GOOGLE_OAUTH_CLIENT_ID="test-id", GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
    GOOGLE_OAUTH_REFRESH_TOKEN="test-refresh", META_PIXEL_ID="1987",
    META_CAPI_ACCESS_TOKEN="test-meta-token",
)
class ConversionTests(TestCase):
    address = "sam.ple+alias@gmail.com"
    browser = "Example Browser/1.0"

    def setUp(self):
        cache.clear()
        self.client = Client(HTTP_USER_AGENT=self.browser)
        self.http = self.enterContext(patch("requests.Session.post", side_effect=self.api))

    @staticmethod
    def api(url, **kwargs):
        if url == "https://oauth2.googleapis.com/token":
            data = {"access_token": "test-oauth", "expires_in": 3600}
        elif url == "https://datamanager.googleapis.com/v1/events:ingest":
            data = {"requestId": "google-ref"}
        elif url == "https://graph.facebook.com/v27.0/1987/events":
            data = {"events_received": 1, "fbtrace_id": "meta-ref"}
        else:
            raise AssertionError(url)
        return Mock(status_code=200, json=lambda: data)

    def choose(self, action="accept"):
        response = self.client.post(
            reverse("privacy:consent"), {"action": action, "revision": consent.revision()},
        )
        self.assertEqual(response.status_code, 302)

    def signup(self):
        password = "example test password 98714"
        self.client.post(reverse("accounts:signup"), {
            "email": self.address, "password1": password, "password2": password,
        })
        url = re.search(r"https://app\.example\.org/accounts/\S+", mail.outbox[-1].body)
        self.assertIsNotNone(url)
        return urlsplit(url.group()).path

    def checkout(self, live=True):
        user = get_user_model().objects.create_user(username="example", email=self.address)
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
        self.client.force_login(user)
        self.choose()
        account = BillingAccount.objects.create(user=user, live=live, subscription_id="sub_foo")
        request = RequestFactory().post("/", HTTP_USER_AGENT=self.browser)
        request.COOKIES = {key: item.value for key, item in self.client.cookies.items()}
        request.user = user
        checkout_ready.send(sender=BillingAccount, request=request, account=account)
        return account

    @staticmethod
    def payment(account, **fields):
        params = {
            "user": account.user, "invoice_id": "in_example", "live": account.live,
            "subscription_id": account.subscription_id, "paid_at": timezone.now(),
            "initial": True, "amount_minor": 2997, "currency": "GBP",
        }
        invoice = InvoicePaid.objects.create(**{**params, **fields})
        invoice_paid.send(sender=InvoicePaid, invoice=invoice, checkout_key=account.checkout_key)
        return invoice

    @staticmethod
    def dispatch(**options):
        output = StringIO()
        call_command("dispatch_conversions", stdout=output, **options)
        return output.getvalue()

    def test_no_preconsent_capture_and_no_signup_tracking_by_default(self):
        self.client.get("/?gclid=first-click")
        self.assertFalse(Attribution.objects.exists())
        self.client.post(self.signup())
        self.assertTrue(EmailAddress.objects.get().verified)
        self.assertFalse(Conversion.objects.exists())
        self.http.assert_not_called()

    def test_verified_signup_hashed_and_attributed_once(self):
        self.choose()
        self.client.get("/?gclid=first-click")
        self.client.get("/?gclid=invalid%20value")
        path = self.signup()
        self.assertFalse(Conversion.objects.exists())
        self.client.post(path)
        self.assertEqual(Conversion.objects.count(), 2)
        address = EmailAddress.objects.get()
        self.assertTrue(address.verified)
        self.assertIsNone(Attribution.objects.get().signup_at)
        email_confirmed.send(sender=EmailAddress, request=None, email_address=address)
        self.assertEqual(Conversion.objects.count(), 2)
        google = Conversion.objects.get(provider="google", kind="signup").payload
        self.assertEqual(google["adIdentifiers"], {"gclid": "first-click"})
        self.assertEqual(
            google["userData"]["userIdentifiers"],
            [{"emailAddress": sha256(b"sample@gmail.com").hexdigest().upper()}],
        )
        meta = Conversion.objects.get(provider="meta", kind="signup").payload
        self.assertEqual(meta["event_name"], "CompleteRegistration")
        self.assertEqual(meta["user_data"]["em"], [sha256(self.address.encode()).hexdigest()])
        self.assertEqual(meta["user_data"]["client_user_agent"], self.browser)
        self.assertNotIn(self.address, str([google, meta]))
        self.http.assert_not_called()

    def test_cannot_track_another_person_confirming_on_a_different_device(self):
        self.choose()
        path = self.signup()
        Client().post(path)
        self.assertTrue(EmailAddress.objects.get().verified)
        self.assertFalse(Conversion.objects.exists())
        self.assertIsNone(Attribution.objects.get().signup_at)

    def test_withdrawal_after_signup_stops_tracking(self):
        self.choose()
        path = self.signup()
        self.choose("reject")
        self.client.post(path)
        self.assertFalse(Conversion.objects.exists())
        self.assertFalse(Attribution.objects.exists())

    def test_invoice_uses_actual_revenue_and_currency_and_ignores_replays(self):
        account = self.checkout()
        payment = self.payment(account)
        invoice_paid.send(sender=InvoicePaid, invoice=payment, checkout_key=account.checkout_key)
        self.payment(account, invoice_id="in_next", initial=False)
        self.assertEqual(Conversion.objects.count(), 2)
        google = Conversion.objects.get(provider="google", kind="purchase").payload
        self.assertEqual(google["conversionValue"], 29.97)
        self.assertEqual(google["currency"], "GBP")
        meta = Conversion.objects.get(provider="meta", kind="purchase").payload
        self.assertEqual(meta["event_name"], "Purchase")
        self.assertEqual(meta["custom_data"], {"value": 29.97, "currency": "GBP"})
        self.assertEqual(meta["event_time"], int(payment.paid_at.timestamp()))
        self.assertEqual(_value(195, "JPY"), 195)
        self.assertEqual(_value(1230, "KWD"), 1.23)
        self.assertEqual(_value(13900, "ISK"), 139)

    def test_testmode_does_not_create_tracking_context(self):
        self.payment(self.checkout(live=False))
        self.assertFalse(Conversion.objects.exists())
        self.assertFalse(Attribution.objects.exists())

    @override_settings(
        STRIPE_LIVE_MODE=True, STRIPE_SECRET_KEY="sk_live_example",
        STRIPE_WEBHOOK_SECRET="whsec_example", STRIPE_PRICES={"GBP": "price_pro"},
        TRACK_SUBSCRIPTION_RENEWALS=True,
    )
    @patch("billing.services.stripe_api")
    def test_only_matching_checkout_invoice_metadata_permits_attribution(self, api):
        account = self.checkout()
        account.customer_id = "cus_example"
        account.save()
        now = int(timezone.now().timestamp())
        api.return_value.subscriptions.list.return_value.to_dict.return_value = {
            "has_more": False,
            "data": [{
                "id": account.subscription_id, "customer": account.customer_id, "livemode": True,
                "status": "active", "currency": "gbp", "latest_invoice": {"status": "paid"},
                "items": {"data": [{
                    "price": {"id": "price_pro"}, "current_period_end": now + 3600,
                }]},
            }],
        }

        def webhook(number, metadata, reason="subscription_create"):
            payload = json.dumps({
                "id": f"evt_{number}", "object": "event", "livemode": True,
                "type": "invoice.payment_succeeded", "data": {"object": {
                    "id": f"in_{number}", "object": "invoice", "livemode": True,
                    "customer": account.customer_id, "currency": "gbp", "amount_paid": 2997,
                    "status": "paid", "billing_reason": reason,
                    "parent": {"subscription_details": {
                        "subscription": account.subscription_id, "metadata": metadata,
                    }},
                    "lines": {"has_more": False, "data": [
                        {"pricing": {"price_details": {"price": "price_pro"}}},
                    ]},
                    "status_transitions": {"paid_at": now},
                }},
            })
            signature = stripe.WebhookSignature.generate_signature_header(payload, "whsec_example")
            response = self.client.post(
                reverse("billing:webhook"), payload, content_type="application/json",
                HTTP_STRIPE_SIGNATURE=signature,
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(has_paid_access(account.user))
            self.assertTrue(InvoicePaid.objects.filter(invoice_id=f"in_{number}").exists())

        webhook(1, None)
        webhook(2, {"billing_checkout_ref": "0" * 32})
        self.assertFalse(Conversion.objects.exists())
        matching = {"billing_checkout_ref": account.checkout_key.hex}
        webhook(3, matching)
        self.assertEqual(Conversion.objects.filter(kind="purchase").count(), 2)
        webhook(4, {}, "subscription_cycle")
        self.assertFalse(Conversion.objects.filter(kind="renewal").exists())
        webhook(5, matching, "subscription_cycle")
        self.assertEqual(Conversion.objects.filter(kind="renewal").count(), 2)
        self.http.assert_not_called()

    def test_ignores_unrelated_invoices_zero_old_and_unverified_payments(self):
        account = self.checkout()
        self.payment(account, invoice_id="in_other", subscription_id="sub_other")
        self.payment(account, invoice_id="in_zero", amount_minor=0)
        self.payment(account, invoice_id="in_old", paid_at=timezone.now() - timedelta(days=9))
        EmailAddress.objects.update(verified=False)
        self.payment(account)
        self.assertFalse(Conversion.objects.exists())

    @override_settings(TRACK_SUBSCRIPTION_RENEWALS=True)
    def test_renewal_must_be_explicit_and_uses_system_context(self):
        account = self.checkout()
        self.payment(account)
        self.payment(account, invoice_id="in_next", initial=False)
        meta = Conversion.objects.get(provider="meta", kind="renewal").payload
        self.assertEqual(meta["action_source"], "system_generated")
        self.assertNotIn("client_user_agent", meta["user_data"])
        self.assertNotIn("event_source_url", meta)
        self.assertEqual(Conversion.objects.filter(kind="renewal").count(), 2)

    def test_withdrawal_purges_pending_deliveries_and_attribution(self):
        account = self.checkout()
        self.payment(account)
        self.assertTrue(Conversion.objects.exists())
        self.choose("reject")
        self.assertFalse(Conversion.objects.exists())
        self.assertFalse(Attribution.objects.exists())
        self.dispatch(send=True)
        self.http.assert_not_called()

    def test_erasure_is_local_and_idempotent(self):
        account = self.checkout()
        self.payment(account)
        erase_for_user(account.user)
        erase_for_user(account.user)
        self.assertFalse(Conversion.objects.exists())
        self.assertFalse(Attribution.objects.exists())
        self.http.assert_not_called()

    def test_dispatch_opt_in_and_mocked_provider_wire_formats(self):
        self.payment(self.checkout())
        self.assertIn("2 queued", self.dispatch())
        with self.settings(DEBUG=True), self.assertRaises(CommandError):
            self.dispatch(send=True)
        self.http.assert_not_called()
        self.assertIn("Accepted 2", self.dispatch(send=True))
        self.dispatch(send=True)
        self.assertEqual(self.http.call_count, 3)
        for call in self.http.call_args_list:
            url = call.args[0]
            self.assertFalse(urlsplit(url).query)
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertTrue(call.kwargs["timeout"])
            if "datamanager" in url:
                data = call.kwargs["json"]
                self.assertEqual(data["destinations"][0]["productDestinationId"], "456")
                self.assertEqual(data["encoding"], "HEX")
                item = Conversion.objects.get(provider="google")
                self.assertEqual(data["events"][0]["transactionId"], item.pk)
                self.assertEqual(item.reference, "google-ref")
            elif "facebook" in url:
                event = json.loads(call.kwargs["data"]["data"])[0]
                item = Conversion.objects.get(provider="meta")
                self.assertEqual(event["event_id"], item.pk)
                self.assertEqual(item.reference, "meta-ref")
        self.assertEqual(Conversion.objects.filter(state="sent", payload={}).count(), 2)

    @override_settings(META_CAPI_ENABLED=False)
    def test_revocation_between_oauth_and_upload(self):
        self.payment(self.checkout())

        def revoke(url, **kwargs):
            self.choose("reject")
            return self.api(url, **kwargs)

        self.http.side_effect = revoke
        self.dispatch(send=True)
        self.assertEqual(self.http.call_count, 1)
        self.assertFalse(Conversion.objects.exists())

    def test_dispatch_rechecks_master_switch(self):
        self.payment(self.checkout())
        with self.settings(ADVERTISING_ENABLED=False):
            self.assertIn("Discarded 2", self.dispatch(send=True))
        self.http.assert_not_called()

    @override_settings(GOOGLE_ADS_ENABLED=False)
    def test_network_retry_preserves_deduplication_and_lease(self):
        self.payment(self.checkout())
        item = Conversion.objects.get()
        self.http.side_effect = requests.Timeout()
        self.assertIn("Rescheduled 1", self.dispatch(send=True))
        self.assertEqual(deliver(item, Mock()), "skipped")
        self.assertGreater(Conversion.objects.get().available_at, timezone.now())
        self.http.side_effect = self.api
        Conversion.objects.update(available_at=timezone.now())
        self.assertIn("Accepted 1", self.dispatch(send=True))
        self.assertEqual(Conversion.objects.get().attempts, 2)
        for call in self.http.call_args_list:
            self.assertEqual(json.loads(call.kwargs["data"]["data"])[0]["event_id"], item.pk)

    def test_permanent_failure_and_exhausted_retries_drop_payload(self):
        self.payment(self.checkout())
        Conversion.objects.filter(provider="google").update(attempts=MAX_ATTEMPTS - 1)
        self.http.side_effect = lambda url, **kwargs: Mock(
            status_code=429 if "oauth" in url else 400,
        )
        with self.assertRaises(CommandError):
            self.dispatch(send=True)
        self.assertEqual(Conversion.objects.filter(state="failed", payload={}).count(), 2)

    def test_cleanup_removes_expired_events_and_grants(self):
        self.payment(self.checkout())
        Conversion.objects.update(occurred_at=timezone.now() - timedelta(days=8))
        self.dispatch(prune=True)
        self.assertFalse(Conversion.objects.exists())
        ConsentReceipt.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        prune()
        self.assertFalse(Attribution.objects.exists())
        self.http.assert_not_called()
