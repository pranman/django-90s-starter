import json
import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import stripe
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .access import configured, has_paid_access
from .models import BillingAccount, WebhookReceipt
from .privacy import prepare_erasure
from .services import BillingUnavailable, sync_account


@override_settings(
    SITE_URL="https://app.example.test",
    STRIPE_LIVE_MODE=False,
    STRIPE_SECRET_KEY="sk_test_example",
    STRIPE_WEBHOOK_SECRET="whsec_example",
    STRIPE_PRICE_ID="price_test",
    STRIPE_PRICES={"GBP": "price_test"},
)
class BillingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="listener", email="u@example.test")
        EmailAddress.objects.create(user=cls.user, email=cls.user.email, verified=True, primary=True)
        cls.account = BillingAccount.objects.create(user=cls.user, live=False, customer_id="cus_a")

    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)
        self.addCleanup(cache.clear)
        api = patch("billing.services.stripe_api")
        self.api = api.start().return_value
        self.addCleanup(api.stop)
        self.sub = {
            "id": "sub_a", "customer": "cus_a", "livemode": False, "status": "active",
            "currency": "gbp",
            "latest_invoice": {"status": "paid"},
            "items": {"data": [{
                "price": {"id": "price_test"}, "current_period_end": int(time.time()) + 3600,
            }]},
        }
        self.remote(self.sub)

    def remote(self, *subs):
        self.api.subscriptions.list.return_value.to_dict.return_value = {
            "data": list(subs), "has_more": False,
        }

    def send(self, kind="customer.subscription.updated", event_id="evt_a", *,
             obj=None, live=False, secret="whsec_example", age=0):
        payload = json.dumps({
            "id": event_id, "object": "event", "type": kind, "livemode": live,
            "data": {"object": obj or self.sub},
        })
        signature = stripe.WebhookSignature.generate_signature_header(
            payload, secret, timestamp=int(time.time()) - age,
        )
        return Client(enforce_csrf_checks=True).post(
            reverse("billing:webhook"), payload, content_type="application/json",
            HTTP_STRIPE_SIGNATURE=signature,
        )

    def test_unconfigured_and_mode_mismatch_fail_closed(self):
        for invalid in ({"STRIPE_SECRET_KEY": ""}, {"STRIPE_SECRET_KEY": "sk_live_wrong"},
                        {"STRIPE_WEBHOOK_SECRET": ""}, {"STRIPE_LIVE_MODE": True}):
            with self.subTest(invalid=invalid), self.settings(**invalid):
                self.assertFalse(configured())
                self.assertFalse(has_paid_access(self.user))
                self.assertEqual(self.client.post(reverse("billing:checkout")).status_code, 503)
                self.assertEqual(self.send().status_code, 503)
        self.assertFalse(self.api.mock_calls)

    def test_checkout_and_portal_require_verified_login_and_post_with_csrf(self):
        for name in ("checkout", "portal"):
            url = reverse(f"billing:{name}")
            csrf = Client(enforce_csrf_checks=True)
            csrf.force_login(self.user)
            self.assertEqual(csrf.post(url).status_code, 403)
            self.assertEqual(Client().post(url).status_code, 302)
            self.assertEqual(self.client.get(url).status_code, 405)
        EmailAddress.objects.update(verified=False)
        self.assertEqual(self.client.post(reverse("billing:checkout")).status_code, 403)
        self.assertFalse(self.api.mock_calls)

    def test_server_chooses_customer_price_and_return_urls_and_reuses_checkout(self):
        self.account.delete()
        self.remote()
        customer = self.api.customers.create.return_value
        customer.id, customer.livemode = "cus_a", False
        sessions = self.api.checkout.sessions
        session = sessions.create.return_value
        session.id, session.url = "cs_a", "https://checkout.stripe.com/c/pay/cs_a"
        session.customer, session.livemode = "cus_a", False
        session.currency = "gbp"
        url = reverse("billing:checkout")
        response = self.client.post(url, {
            "customer": "cus_victim", "price": "price_fake", "success_url": "https://evil.invalid",
        })
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.url, session.url)
        account = BillingAccount.objects.get(user=self.user)
        self.assertEqual(account.customer_id, "cus_a")
        self.assertEqual(account.checkout_id, "cs_a")
        self.api.customers.create.assert_called_once_with(
            {"email": self.user.email}, options={"idempotency_key": f"customer:{account.pk}"},
        )
        params = sessions.create.call_args.args[0]
        self.assertEqual(params["customer"], "cus_a")
        self.assertEqual(params["mode"], "subscription")
        self.assertEqual(params["subscription_data"], {
            "metadata": {"billing_checkout_ref": account.checkout_key.hex},
        })
        self.assertEqual(params["line_items"], [{"price": "price_test", "quantity": 1}])
        self.assertEqual(params["success_url"], "https://app.example.test/billing/success/")
        self.assertEqual(params["cancel_url"], "https://app.example.test/billing/")
        self.assertEqual(sessions.create.call_args.kwargs["options"]["idempotency_key"],
                         f"checkout:{account.checkout_key}")
        sessions.retrieve.return_value.to_dict.return_value = {
            "status": "open", "customer": "cus_a", "livemode": False, "url": session.url,
            "currency": "gbp",
            "line_items": {"data": [{"price": {"id": "price_test"}}]},
        }
        self.assertEqual(self.client.post(url).url, session.url)
        sessions.create.assert_called_once()
        self.assertFalse(has_paid_access(self.user))

    def test_closed_session_must_expire_before_key_rotates(self):
        self.remote()
        self.account.checkout_id = "cs_old"
        self.account.save()
        sessions = self.api.checkout.sessions
        previous = {"status": "complete", "customer": "cus_a", "livemode": False}
        sessions.retrieve.return_value.to_dict.return_value = previous
        url = reverse("billing:checkout")
        self.assertRedirects(self.client.post(url), reverse("billing:plans"),
                             fetch_redirect_response=False)
        sessions.create.assert_not_called()
        previous["status"] = "expired"
        fresh = sessions.create.return_value
        fresh.id, fresh.url = "cs_new", "https://checkout.stripe.com/new"
        fresh.customer, fresh.livemode = "cus_a", False
        fresh.currency = "gbp"
        old_key = self.account.checkout_key
        self.assertEqual(self.client.post(url).url, fresh.url)
        self.account.refresh_from_db()
        self.assertNotEqual(self.account.checkout_key, old_key)

    def test_subscription_already_exists(self):
        for status in ("active", "past_due", "unpaid", "incomplete", "paused"):
            self.sub["status"] = status
            self.assertRedirects(self.client.post(reverse("billing:checkout")),
                                 reverse("billing:plans"), fetch_redirect_response=False)
        self.api.checkout.sessions.create.assert_not_called()

    def test_portal_only_opens_for_own_customer_and_stripe_origin(self):
        create = self.api.billing_portal.sessions.create
        create.return_value.url = "https://billing.stripe.com/session"
        url = reverse("billing:portal")
        response = self.client.post(url, {"customer": "cus_victim"})
        self.assertEqual(response.status_code, 303)
        self.assertIn("no-store", response["Cache-Control"])
        create.assert_called_once_with({
            "customer": "cus_a", "return_url": "https://app.example.test/billing/",
        })
        create.return_value.url = "https://billing.stripe.com.evil.invalid/"
        self.assertEqual(self.client.post(url).status_code, 503)

    def test_session_rate_limit(self):
        self.api.billing_portal.sessions.create.return_value.url = "https://billing.stripe.com/x"
        for _ in range(10):
            self.client.post(reverse("billing:portal"))
        self.assertEqual(self.client.post(reverse("billing:checkout")).status_code, 429)
        self.api.subscriptions.list.assert_not_called()

    def test_reject_forged_stale_wrong_mode_or_missing_signatures(self):
        self.assertEqual(self.send(secret="whsec_wrong").status_code, 400)
        self.assertEqual(self.send(age=400).status_code, 400)
        self.assertEqual(self.send(live=True).status_code, 400)
        self.assertEqual(self.client.post(reverse("billing:webhook")).status_code, 400)
        self.assertFalse(self.api.mock_calls)
        self.assertFalse(WebhookReceipt.objects.exists())

    def test_unknown_customer_or_event_cannot_grant_access(self):
        self.assertEqual(self.send(obj={"customer": "cus_z", "metadata": {"user": self.user.pk}}).status_code, 200)
        self.assertEqual(self.send("customer.updated").status_code, 200)
        self.assertFalse(self.api.mock_calls)
        self.assertFalse(has_paid_access(self.user))

    def test_duplicate_and_out_of_order_events_use_current_stripe_state(self):
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.send().status_code, 200)
        self.api.subscriptions.list.assert_called_once()
        self.assertEqual(WebhookReceipt.objects.count(), 1)
        with self.assertNumQueries(1):
            self.assertTrue(has_paid_access(self.user))
        with self.settings(STRIPE_LIVE_MODE=True, STRIPE_SECRET_KEY="sk_live_example"):
            self.assertFalse(has_paid_access(self.user))
        self.remote()
        self.assertEqual(self.send("customer.subscription.deleted", "evt_b").status_code, 200)
        self.assertFalse(has_paid_access(self.user))
        self.assertEqual(self.send("customer.subscription.created", "evt_old").status_code, 200)
        self.assertFalse(has_paid_access(self.user))

    def test_denies_past_due_unpaid_paused_multiple_or_unrecognised_subscriptions(self):
        for delta in ({"status": "past_due"}, {"status": "unpaid"},
                      {"latest_invoice": {"status": "open"}}, {"pause_collection": {"behavior": "void"}},
                      {"cancel_at": int(time.time()) - 60}):
            self.remote({**self.sub, **delta})
            sync_account(self.account)
            self.assertFalse(has_paid_access(self.user))
        self.remote(self.sub, self.sub)
        sync_account(self.account)
        self.assertFalse(has_paid_access(self.user))
        self.sub["items"]["data"][0]["price"]["id"] = "price_other"
        self.remote(self.sub)
        sync_account(self.account)
        self.assertFalse(has_paid_access(self.user))

    def test_expiration_denies_even_without_a_webhook(self):
        sync_account(self.account)
        self.assertTrue(has_paid_access(self.user))
        BillingAccount.objects.update(paid_until=timezone.now() - timedelta(seconds=1))
        self.assertFalse(has_paid_access(self.user))

    def test_signed_customer_deletion_revokes_existing_access(self):
        sync_account(self.account)
        self.assertEqual(self.send("customer.deleted", obj={"id": "cus_a"}).status_code, 200)
        self.assertFalse(BillingAccount.objects.exists())
        self.assertFalse(has_paid_access(self.user))

    def test_stripe_failure_denies_and_leaves_event_retryable(self):
        sync_account(self.account)
        self.api.subscriptions.list.side_effect = stripe.APIConnectionError("unreachable")
        response = self.send()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"unreachable", response.content)
        self.assertFalse(WebhookReceipt.objects.exists())
        self.assertFalse(has_paid_access(self.user))
        self.api.subscriptions.list.side_effect = None
        self.assertEqual(self.send().status_code, 200)
        self.assertTrue(has_paid_access(self.user))

    def test_overlapping_refresh_cannot_restore_revoked_access(self):
        stale = BillingAccount.objects.get(pk=self.account.pk)
        self.remote()
        sync_account(self.account)
        self.remote(self.sub)
        with self.assertRaises(BillingUnavailable):
            sync_account(stale, event_id="evt_late")
        self.assertFalse(WebhookReceipt.objects.exists())
        self.assertFalse(has_paid_access(self.user))

    def test_reconciliation_command(self):
        call_command("sync_billing", customer="cus_a", stdout=StringIO())
        self.assertTrue(has_paid_access(self.user))

    def test_success_page_is_not_proof_of_payment(self):
        response = self.client.get(reverse("billing:success"), {"session_id": "cs_a"})
        self.assertContains(response, "Waiting for confirmation")
        self.assertFalse(has_paid_access(self.user))
        self.assertFalse(self.api.mock_calls)
        sync_account(self.account)
        self.assertRedirects(self.client.get(reverse("billing:success")), reverse("pro"),
                             fetch_redirect_response=False)

    def test_existing_lease_denies_overlapping_requests_without_a_stripe_call(self):
        BillingAccount.objects.update(checkout_lock_until=timezone.now() + timedelta(minutes=1))
        self.assertEqual(self.client.post(reverse("billing:checkout")).status_code, 503)
        self.assertFalse(self.api.mock_calls)

    @override_settings(STRIPE_PRICES={"GBP": "price_test", "EUR": "price_euro"})
    def test_currency_switch_retires_old_url_and_does_not_change_subscription(self):
        self.remote()
        session = self.client.session
        session["region_currency"] = "EUR"
        session.save()
        BillingAccount.objects.update(checkout_id="cs_old")
        sessions = self.api.checkout.sessions
        sessions.retrieve.return_value.to_dict.return_value = {
            "customer": "cus_a", "livemode": False, "status": "open", "currency": "gbp",
            "line_items": {"data": [{"price": {"id": "price_test"}}]},
        }
        sessions.expire.return_value.status = "expired"
        fresh = sessions.create.return_value
        fresh.id, fresh.url = "cs_new", "https://checkout.stripe.com/new"
        fresh.customer, fresh.livemode, fresh.currency = "cus_a", False, "eur"
        self.assertEqual(self.client.post(reverse("billing:checkout"), {"currency": "GBP"}).url,
                         fresh.url)
        sessions.expire.assert_called_once_with("cs_old")
        params = sessions.create.call_args.args[0]
        self.assertEqual(params["line_items"][0]["price"], "price_euro")
        self.assertEqual(params["currency"], "eur")
        self.assertEqual(params["adaptive_pricing"], {"enabled": False})
        self.remote(self.sub)
        self.assertEqual(self.client.post(reverse("billing:checkout")).status_code, 302)
        self.assertTrue(has_paid_access(self.user))
        self.assertContains(self.client.get(reverse("billing:plans")), "Pro is active in GBP")
        sessions.create.assert_called_once()

    def invoice(self, **kwargs):
        return {
            "id": "in_paid", "object": "invoice", "livemode": False, "customer": "cus_a",
            "currency": "gbp", "amount_paid": 975, "status": "paid",
            "billing_reason": "subscription_create",
            "parent": {"subscription_details": {"subscription": "sub_a"}},
            "lines": {"has_more": False, "data": [
                {"pricing": {"price_details": {"price": "price_test"}}},
            ]},
            "status_transitions": {"paid_at": int(time.time())},
            **kwargs,
        }

    def test_one_purchase_per_paid_invoice_including_renewals(self):
        from .models import InvoicePaid

        with patch("billing.invoices.invoice_paid.send") as signal:
            for event in ("evt_a", "evt_a", "evt_b"):
                self.assertEqual(self.send("invoice.payment_succeeded", event, obj=self.invoice()).status_code, 200)
            signal.assert_called_once()
            invoice = signal.call_args.kwargs["invoice"]
            self.assertIsNone(signal.call_args.kwargs["checkout_key"])
            self.assertTrue(invoice.initial)
            self.assertEqual(invoice.user_id, self.user.pk)
            self.assertEqual((invoice.amount_minor, invoice.currency), (975, "GBP"))
            self.send("invoice.payment_succeeded", "evt_c",
                      obj=self.invoice(id="in_renew", billing_reason="subscription_cycle"))
            self.assertFalse(signal.call_args.kwargs["invoice"].initial)
            self.assertEqual(signal.call_count, 2)
        self.assertEqual(InvoicePaid.objects.count(), 2)

    def test_non_sales_do_not_create_conversion_records(self):
        from .models import InvoicePaid

        for index, changed in enumerate([
            {"status": "open"}, {"amount_paid": 0}, {"amount_paid_off_stripe": 100},
            {"billing_reason": "manual"}, {"currency": "eur"}, {"livemode": True},
            {"parent": None}, {"lines": {"data": [], "has_more": False}},
        ]):
            self.send("invoice.payment_succeeded", f"evt_{index}", obj=self.invoice(**changed))
        self.assertFalse(InvoicePaid.objects.exists())

    def test_erasure_requires_completed_review_and_no_pending_billing(self):
        sync_account(self.account)
        self.assertFalse(prepare_erasure(self.user))
        self.remote()
        sync_account(self.account)
        BillingAccount.objects.update(checkout_lock_until=timezone.now() + timedelta(minutes=1))
        self.assertFalse(prepare_erasure(self.user))
        BillingAccount.objects.update(checkout_lock_until=None)
        self.assertTrue(prepare_erasure(self.user))
        self.assertFalse(BillingAccount.objects.exists())

    def outstanding_checkout(self):
        self.remote()
        BillingAccount.objects.update(
            checkout_id="cs_wait", checkout_lock_until=timezone.now() - timedelta(hours=2),
        )
        session = {
            "id": "cs_wait", "customer": "cus_a", "livemode": False,
            "mode": "subscription", "status": "expired", "subscription": None,
        }
        self.api.checkout.sessions.retrieve.return_value.to_dict.return_value = session
        return session

    @staticmethod
    def sync_customer():
        call_command("sync_billing", customer="cus_a", stdout=StringIO(), stderr=StringIO())

    def test_erasure_holds_after_lease_until_targeted_sync_confirms_expiration(self):
        self.outstanding_checkout()
        self.assertFalse(prepare_erasure(self.user))
        self.assertFalse(self.api.mock_calls)
        call_command("sync_billing", stdout=StringIO())
        self.api.checkout.sessions.retrieve.assert_not_called()
        self.assertFalse(prepare_erasure(self.user))
        previous = self.account.checkout_key
        self.sync_customer()
        self.account.refresh_from_db()
        self.assertEqual(self.account.checkout_id, "")
        self.assertNotEqual(self.account.checkout_key, previous)
        self.api.checkout.sessions.expire.assert_not_called()
        self.assertTrue(prepare_erasure(self.user))

    def test_terminal_subscription_releases_completed_checkout(self):
        session = self.outstanding_checkout()
        session.update(status="complete", subscription={**self.sub, "status": "canceled"})
        self.sync_customer()
        self.assertTrue(prepare_erasure(self.user))

    def test_open_mismatched_and_unconfirmed_sessions_remain_blocked(self):
        session = self.outstanding_checkout()
        retrieve = self.api.checkout.sessions.retrieve
        for change in (
            {"status": "open"}, {"status": "complete"}, {"id": "cs_unknown"},
            {"customer": "cus_other"}, {"livemode": True}, {"mode": "payment"},
            {"status": "complete", "subscription": self.sub},
            {"status": "complete", "subscription": "sub_unexpanded"},
        ):
            with self.subTest(change=change):
                retrieve.return_value.to_dict.return_value = {**session, **change}
                with self.assertRaises(CommandError):
                    self.sync_customer()
                self.assertFalse(prepare_erasure(self.user))
        retrieve.side_effect = stripe.APIConnectionError("unavailable")
        with self.assertRaises(CommandError):
            self.sync_customer()
        self.assertFalse(prepare_erasure(self.user))
        self.api.checkout.sessions.expire.assert_not_called()

    def test_reconciliation_cannot_release_a_concurrent_checkout(self):
        self.outstanding_checkout()
        retrieve = self.api.checkout.sessions.retrieve

        def swap_session(*args):
            BillingAccount.objects.update(checkout_id="cs_new")
            return retrieve.return_value

        retrieve.side_effect = swap_session
        with self.assertRaises(CommandError):
            self.sync_customer()
        self.account.refresh_from_db()
        self.assertEqual(self.account.checkout_id, "cs_new")
        self.assertFalse(prepare_erasure(self.user))
