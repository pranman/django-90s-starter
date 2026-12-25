"""Public consent, staff approvals and provider integration, with no outbound I/O."""
import hmac
import json
import time
from base64 import b64encode
from datetime import timedelta
from io import StringIO
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import campaigns, consent
from .mail import DeliveryError
from .models import Campaign, Delivery, Subscriber
from .privacy import erase_for_user

LOCAL = {
    "NEWSLETTER_ENABLED": True,
    "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
    "SITE_URL": "https://app.example.org",
    "CACHES": {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                           "LOCATION": "newsletter-tests"}},
}
LIVE_STUB = {
    "DEBUG": False, "RESEND_API_KEY": "re_test_only",
    "EMAIL_BACKEND": "newsletter.mail.ResendBackend",
}
RECIPIENT = "reader@example.org"


@override_settings(**LOCAL)
class SignupTests(TestCase):
    def setUp(self):
        cache.clear()
        self.join = reverse("newsletter:signup")
        self.data = {"email": RECIPIENT, "consent": "on"}

    def test_consent_and_email_validation_are_required(self):
        for data in ({"email": RECIPIENT}, {"email": "invalid", "consent": "on"}):
            response = self.client.post(self.join, data)
            self.assertTrue(response.context["signup_form"].errors)
        self.assertFalse(Subscriber.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_confirm_requires_explicit_post_and_deduplicates(self):
        response = self.client.post(self.join, self.data)
        self.assertRedirects(response, reverse("newsletter:requested"))
        self.client.post(self.join, {**self.data, "email": RECIPIENT.upper()})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Subscriber.objects.count(), 1)
        link = next(line for line in mail.outbox[0].body.splitlines() if "/confirm/" in line)
        self.assertEqual(urlsplit(link).netloc, "app.example.org")
        path = urlsplit(link).path
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(Subscriber.objects.get().status, Subscriber.Status.PENDING)
        self.assertEqual(self.client.post(path).status_code, 200)
        self.assertEqual(Subscriber.objects.get().status, Subscriber.Status.ACTIVE)
        self.assertEqual(self.client.post(path).status_code, 400)
        cache.clear()
        self.client.post(self.join, self.data)
        self.assertEqual(len(mail.outbox), 1)

    def test_expired_or_forged_confirmation_never_subscribes(self):
        recipient = consent.prepare_subscription(RECIPIENT)
        with patch("django.core.signing.time.time", return_value=time.time() - 90000):
            url = consent.link("confirm", recipient.consent_id, "")
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertEqual(self.client.post(url[:-1] + "x/").status_code, 400)
        self.assertEqual(Subscriber.objects.get().status, Subscriber.Status.PENDING)

    def test_csrf_and_signed_one_click_capability(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(self.join, self.data).status_code, 403)
        sub = consent.prepare_subscription(RECIPIENT)
        consent.confirm_subscription(sub.consent_id)
        url = consent.link("unsubscribe", sub.consent_id, "")
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(client.post(url, {}).status_code, 403)
        self.assertEqual(Subscriber.objects.get().status, Subscriber.Status.ACTIVE)
        payload = "List-Unsubscribe=One-Click"
        for _ in range(2):
            response = client.post(url, payload, content_type="application/x-www-form-urlencoded")
            self.assertEqual((response.status_code, response.content), (200, b""))
        sub.refresh_from_db()
        self.assertEqual(sub.status, Subscriber.Status.OUT)
        self.assertFalse(sub.email)
        self.assertEqual(client.post(url[:-1] + "x/", {"List-Unsubscribe": "One-Click"}).status_code, 400)
        rejoined = consent.prepare_subscription(RECIPIENT)
        self.assertNotEqual(rejoined.consent_id, sub.consent_id)
        self.assertFalse(consent.confirm_subscription(sub.consent_id))

    @override_settings(NEWSLETTER_ENABLED=False)
    def test_paused_list_still_accepts_opt_out(self):
        self.assertEqual(self.client.post(self.join, self.data).status_code, 503)
        sub = consent.prepare_subscription(RECIPIENT)
        self.client.post(consent.link("unsubscribe", sub.consent_id, ""))
        self.assertEqual(Subscriber.objects.get().status, Subscriber.Status.OUT)

    def test_erasure_suppresses_only_verified_emails(self):
        user = get_user_model().objects.create_user("reader", email=RECIPIENT)
        EmailAddress.objects.create(user=user, email=RECIPIENT, verified=True)
        EmailAddress.objects.create(user=user, email="unverified@example.org", verified=False)
        consent.request_confirmation(RECIPIENT)
        other = consent.prepare_subscription("unverified@example.org")
        erase_for_user(user)
        erase_for_user(user)
        sub = Subscriber.objects.get(fingerprint=consent.fingerprint(RECIPIENT))
        self.assertEqual((sub.status, sub.email), (Subscriber.Status.ERASED, ""))
        self.assertIsNone(consent.prepare_subscription(RECIPIENT))
        other.refresh_from_db()
        self.assertEqual(other.email, "unverified@example.org")
        self.assertEqual(other.status, Subscriber.Status.PENDING)

    def test_erasing_a_non_subscriber_does_not_store_a_new_fingerprint(self):
        user = get_user_model().objects.create_user("reader", email=RECIPIENT)
        EmailAddress.objects.create(user=user, email=RECIPIENT, verified=True)
        erase_for_user(user)
        erase_for_user(user)
        self.assertFalse(Subscriber.objects.exists())
        self.assertIsNotNone(consent.prepare_subscription(RECIPIENT))
        self.assertFalse(mail.outbox)


@override_settings(**LOCAL)
class CampaignTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_superuser("editor", "staff@example.org")
        self.sub = consent.prepare_subscription(RECIPIENT)
        consent.confirm_subscription(self.sub.consent_id)
        self.draft = Campaign.objects.create(subject="September update", body="Hello, reader!")

    def queue(self):
        token = campaigns.review(self.draft, self.staff)["review_token"]
        return campaigns.approve(self.draft.pk, self.staff, token)

    def test_staff_draft_through_review_and_local_worker_with_csrf(self):
        editor = get_user_model().objects.create_user("author", is_staff=True)
        editor.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="newsletter",
            codename__in=["add_campaign", "change_campaign", "view_campaign", "send_campaign"],
        ))
        client = Client(enforce_csrf_checks=True)
        client.force_login(editor)
        add = reverse("admin:newsletter_campaign_add")
        form = client.get(add)
        self.assertContains(form, "Save a draft")
        response = client.post(add, {
            "subject": "A new issue", "body": "Welcome!\n<b>Plain text</b>",
            "_continue": "1", "csrfmiddlewaretoken": str(form.context["csrf_token"]),
        }, follow=True)
        draft = Campaign.objects.get(subject="A new issue")
        url = reverse("admin:newsletter_campaign_review", args=[draft.pk])
        self.assertContains(response, f'href="{url}"')
        self.assertFalse(Delivery.objects.exists())
        preview = client.get(url)
        self.assertContains(preview, "Queue local preview")
        self.assertContains(preview, "&lt;b&gt;Plain text&lt;/b&gt;")
        self.assertNotContains(preview, RECIPIENT)
        data = {"approve": "yes", "token": preview.context["review_token"]}
        self.assertEqual(client.post(url, data).status_code, 403)
        self.assertFalse(Delivery.objects.exists())
        data["csrfmiddlewaretoken"] = str(preview.context["csrf_token"])
        queued = client.post(url, data, follow=True)
        self.assertContains(queued, "Queued (1)")
        self.assertContains(queued, "Queued 1 delivery")
        self.assertNotContains(queued, "Review saved draft")
        self.assertEqual(Delivery.objects.get().campaign.queued_by, editor)
        self.assertFalse(mail.outbox)
        call_command("deliver_newsletters", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [RECIPIENT])
        self.assertIn(draft.body, mail.outbox[0].body)
        self.assertEqual(Delivery.objects.get().status, Delivery.Status.PREVIEW)

    def test_editor_without_send_permission_can_preview_but_cannot_queue(self):
        editor = get_user_model().objects.create_user("author", is_staff=True)
        editor.user_permissions.add(Permission.objects.get(
            content_type__app_label="newsletter", codename="change_campaign",
        ))
        self.client.force_login(editor)
        url = reverse("admin:newsletter_campaign_review", args=[self.draft.pk])
        preview = self.client.get(url)
        self.assertContains(preview, "Preview only")
        self.assertContains(preview, self.draft.body)
        self.assertNotContains(preview, "Queue local preview")
        data = {"approve": "yes", "token": preview.context["review_token"]}
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.assertFalse(Delivery.objects.exists())

    def test_local_preview_never_uses_external_mail_backend(self):
        self.queue()
        with self.settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend"):
            with patch("newsletter.campaigns.EmailMessage.send") as send:
                self.assertEqual(campaigns.dispatch(campaigns.claim()), Delivery.Status.CHECK)
                send.assert_not_called()

    def test_review_requires_explicit_approval_and_freezes_selection(self):
        consent.prepare_subscription("pending@example.org")
        self.client.force_login(self.staff)
        url = reverse("admin:newsletter_campaign_review", args=[self.draft.pk])
        response = self.client.get(url)
        self.assertContains(response, "Queue local preview")
        self.assertEqual(response.context["count"], 1)
        token = response.context["review_token"]
        self.client.post(url, {"token": token})
        self.assertFalse(Delivery.objects.exists())
        self.client.post(url, {"token": token, "approve": "yes"})
        self.client.post(url, {"token": token, "approve": "yes"})
        self.assertEqual(Delivery.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 0)
        change = reverse("admin:newsletter_campaign_change", args=[self.draft.pk])
        self.assertEqual(self.client.post(change, {"subject": "Edits after approval"}).status_code, 403)
        self.assertEqual(Campaign.objects.get().subject, self.draft.subject)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Delivery.objects.create(campaign=self.draft, subscriber=self.sub, consent_id=self.sub.consent_id)

    def test_recheck_approval_and_sender_permission(self):
        token = campaigns.review(self.draft, self.staff)["review_token"]
        editor = get_user_model().objects.create_user("helper", is_staff=True)
        with self.assertRaises(PermissionDenied):
            campaigns.approve(self.draft.pk, editor, token)
        self.draft.body = "New words"
        self.draft.save()
        with self.assertRaises(campaigns.ReviewError):
            campaigns.approve(self.draft.pk, self.staff, token)
        token = campaigns.review(self.draft, self.staff)["review_token"]
        sub = consent.prepare_subscription("new@example.org")
        consent.confirm_subscription(sub.consent_id)
        with self.assertRaises(campaigns.ReviewError):
            campaigns.approve(self.draft.pk, self.staff, token)
        self.assertFalse(Delivery.objects.exists())

    def test_worker_previews_once_per_person_with_individual_unsubscribe_urls(self):
        second = consent.prepare_subscription("second@example.org")
        consent.confirm_subscription(second.consent_id)
        self.assertEqual(self.queue(), 2)
        for count in (1, 2, 2):
            call_command("deliver_newsletters", limit=1, stdout=StringIO())
            self.assertEqual(len(mail.outbox), count)
        self.assertEqual(Delivery.objects.filter(status=Delivery.Status.PREVIEW).count(), 2)
        links = set()
        for message in mail.outbox:
            self.assertEqual(len(message.recipients()), 1)
            link = message.extra_headers["List-Unsubscribe"][1:-1]
            self.assertIn(link, message.body)
            self.assertEqual(message.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
            links.add(link)
        self.assertEqual(len(links), 2)

    def test_revocation_between_claim_and_dispatch_wins(self):
        self.queue()
        claim = campaigns.claim()
        consent.unsubscribe(self.sub.consent_id)
        renewed = consent.prepare_subscription(RECIPIENT)
        consent.confirm_subscription(renewed.consent_id)
        self.assertEqual(campaigns.dispatch(claim), Delivery.Status.SKIPPED)
        self.assertFalse(mail.outbox)

    @override_settings(**LIVE_STUB)
    @patch("newsletter.mail.requests.post")
    def test_retry_reuses_the_provider_key_with_an_identical_body(self, post):
        self.queue()
        post.side_effect = requests.Timeout()
        self.assertEqual(campaigns.dispatch(campaigns.claim()), Delivery.Status.READY)
        self.assertIsNone(campaigns.claim())
        Delivery.objects.update(due_at=timezone.now())
        post.side_effect = None
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"id": "provider-id"}
        self.assertEqual(campaigns.dispatch(campaigns.claim()), Delivery.Status.ACCEPTED)
        self.assertEqual(post.call_args_list[0], post.call_args_list[1])
        self.assertEqual(Delivery.objects.get().provider_id, "provider-id")
        self.assertIn("Idempotency-Key", post.call_args.kwargs["headers"])
        self.assertFalse(post.call_args.kwargs["allow_redirects"])

    @override_settings(**LIVE_STUB)
    @patch("newsletter.mail.requests.post")
    def test_do_not_resend_uncertain_deliveries_after_provider_window(self, post):
        self.queue()
        campaigns.claim()
        self.assertIsNone(campaigns.claim())
        old = timezone.now() - timedelta(hours=24)
        Delivery.objects.update(due_at=old, first_attempt_at=old)
        self.assertEqual(campaigns.dispatch(campaigns.claim()), Delivery.Status.CHECK)
        post.assert_not_called()


@override_settings(**LIVE_STUB)
class ResendTests(TestCase):
    @patch("newsletter.mail.requests.post")
    def test_account_mail_and_provider_errors(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"id": "id"}
        self.assertEqual(mail.send_mail("Verify", "Body", "app@example.org", [RECIPIENT]), 1)
        self.assertEqual(post.call_args.args[0], "https://api.resend.com/emails")
        self.assertEqual(post.call_args.kwargs["json"]["to"], [RECIPIENT])
        self.assertNotIn("headers", post.call_args.kwargs["json"])
        post.return_value.status_code = 403
        with self.assertRaises(DeliveryError):
            mail.send_mail("Verify", "Body", "app@example.org", [RECIPIENT])
        with override_settings(DEBUG=True), self.assertRaises(DeliveryError):
            mail.send_mail("Verify", "Body", "app@example.org", [RECIPIENT])
        self.assertEqual(post.call_count, 2)

    def test_signed_provider_suppression_is_idempotent_and_rejects_stale_events(self):
        key = b"example-test-only"
        endpoint = reverse("newsletter:webhook")
        client = Client(enforce_csrf_checks=True)

        def post_event(event, timestamp, valid=True):
            payload = json.dumps({"type": event, "data": {"to": [RECIPIENT]}})
            signed = f"msg_test.{timestamp}.{payload}".encode()
            signature = b64encode(hmac.digest(key, signed, "sha256")).decode()
            return client.post(
                endpoint, payload, content_type="application/json", headers={
                    "svix-id": "msg_test", "svix-timestamp": str(timestamp),
                    "svix-signature": "v1," + (signature if valid else "invalid"),
                },
            )

        now = int(time.time())
        with override_settings(RESEND_WEBHOOK_SECRET="whsec_" + b64encode(key).decode()):
            self.assertEqual(post_event("email.bounced", now, False).status_code, 400)
            self.assertEqual(post_event("email.bounced", now - 3600).status_code, 400)
            self.assertFalse(Subscriber.objects.exists())
            for event in ("email.bounced", "email.complained", "email.suppressed"):
                self.assertEqual(post_event(event, now).status_code, 204)
                self.assertIsNone(consent.prepare_subscription(RECIPIENT))
            self.assertEqual(Subscriber.objects.get().status, Subscriber.Status.BLOCKED)
