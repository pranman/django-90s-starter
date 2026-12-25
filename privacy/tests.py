from datetime import timedelta
from io import StringIO
from unittest.mock import Mock, patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from billing.models import BillingAccount
from marketing.delivery import deliver
from marketing.models import Conversion
from newsletter.consent import link, prepare_subscription
from newsletter.models import Subscriber
from pages.models import SavedPick

from .erasure import ReviewBlocked, open_request, resolve, withdraw_request
from .models import AccountSession, ConsentReceipt, ErasureRequest
from .services import COOKIE, can_track, current_consent, link_consent, matches_receipt, revision

User = get_user_model()
State = ErasureRequest.State


@override_settings(
    ANALYTICS_ENABLED=True, ADVERTISING_ENABLED=True,
    GOOGLE_ADS_ENABLED=True, META_CAPI_ENABLED=False, TRACK_SUBSCRIPTION_RENEWALS=False,
)
class ConsentTests(TestCase):
    def choose(self, action="save", **fields):
        return self.client.post(
            reverse("privacy:consent"), {"action": action, "revision": revision(), **fields}
        )

    def test_default_off_and_equal_choices_with_no_third_party_requests(self):
        page = self.client.get(reverse("home"))
        self.assertContains(page, "data-cookie-auto")
        for label in ("Essential", "Analytics", "Marketing", "Reject optional", "Accept all", "Save choices"):
            self.assertContains(page, label)
        self.assertNotContains(page, "googletagmanager.com")
        self.assertNotContains(page, "connect.facebook.net")
        self.assertNotIn(COOKIE, page.cookies)
        self.assertFalse(page.context["consent"].advertising)
        preferences = self.client.get(reverse("privacy:preferences"))
        self.assertNotContains(preferences, 'name="analytics" checked')
        self.assertNotContains(preferences, 'name="advertising" checked')
        for scope in ("dialog", "preferences"):
            for name in ("analytics", "marketing"):
                self.assertContains(preferences, f'id="{scope}-{name}"', count=1)
        self.assertFalse(ConsentReceipt.objects.exists())

    def test_consent_requires_post_and_csrf_and_avoids_external_redirect(self):
        path = reverse("privacy:consent")
        self.assertEqual(self.client.get(path).status_code, 405)
        self.assertEqual(Client(enforce_csrf_checks=True).post(path, {"action": "accept"}).status_code, 403)
        response = self.choose("reject", next="//outside.example/")
        self.assertRedirects(response, reverse("privacy:preferences"))
        self.assertTrue(response.cookies[COOKIE]["httponly"])
        self.assertEqual(response.cookies[COOKIE]["samesite"], "Lax")
        self.assertFalse(ConsentReceipt.objects.exists())
        home = self.client.get(reverse("home"))
        self.assertNotContains(home, "data-cookie-auto")
        self.assertContains(home, 'id="cookie-dialog"')

    @override_settings(
        ANALYTICS_ENABLED=False, ADVERTISING_ENABLED=False,
        GOOGLE_ADS_ENABLED=False, META_CAPI_ENABLED=False,
    )
    def test_disabled_services_remember_independent_choices_without_granting_access(self):
        owner = User.objects.create_user("visitor")
        self.client.force_login(owner)
        first = self.client.get(reverse("home"))
        self.assertContains(first, "data-cookie-auto")
        self.assertContains(first, "No optional services are active")
        for analytics, advertising in ((True, False), (False, True), (True, True)):
            with self.subTest(analytics=analytics, advertising=advertising):
                self.choose(
                    "accept" if analytics and advertising else "save",
                    analytics="on" if analytics else "", advertising="on" if advertising else "",
                )
                settings_page = self.client.get(reverse("privacy:preferences"))
                choice = settings_page.context["consent"]
                self.assertEqual(choice.analytics_selected, analytics)
                self.assertEqual(choice.advertising_selected, advertising)
                self.assertFalse(choice.analytics)
                self.assertFalse(choice.advertising)
                self.assertIsNone(choice.id)
                self.assertFalse(can_track(owner.pk, choice.id))
                self.assertNotContains(self.client.get(reverse("home")), "data-cookie-auto")
                for name, selected in (("analytics", analytics), ("advertising", advertising)):
                    self.assertContains(settings_page, f'name="{name}" checked', count=2 if selected else 0)
        self.assertFalse(ConsentReceipt.objects.exists())
        for enabled in ({"ANALYTICS_ENABLED": True}, {"ADVERTISING_ENABLED": True, "GOOGLE_ADS_ENABLED": True}):
            with self.settings(**enabled):
                page = self.client.get(reverse("home"))
                self.assertContains(page, "data-cookie-auto")
                self.assertFalse(page.context["consent"].decided)
                self.assertFalse(can_track(owner.pk, choice.id))

    @override_settings(ANALYTICS_ENABLED=False, ADVERTISING_ENABLED=False)
    def test_anonymous_inactive_preferences_are_signed_and_do_not_query_the_database(self):
        self.choose(analytics="on")
        with self.assertNumQueries(0):
            page = self.client.get(reverse("home"))
            choice = page.context["consent"]
            self.assertTrue(choice.analytics_selected)
            self.assertFalse(choice.advertising_selected)
            self.assertIsNone(choice.id)
            self.assertNotContains(page, "data-cookie-auto")
        self.client.cookies[COOKIE] = self.client.cookies[COOKIE].value + "changed"
        self.assertContains(self.client.get(reverse("home")), "data-cookie-auto")
        self.assertFalse(ConsentReceipt.objects.exists())

    @override_settings(NEWSLETTER_ENABLED=True)
    def test_newsletter_signup_popup_only_when_available(self):
        path = reverse("newsletter:signup")
        page = self.client.get(path + "?gclid=private-click")
        self.assertContains(page, "data-cookie-auto")
        self.assertEqual(page.context["cookie_return_path"], path)
        with self.settings(NEWSLETTER_ENABLED=False):
            self.assertNotContains(self.client.get(path), "data-cookie-auto", status_code=503)
        self.assertRedirects(self.choose("reject", next=path), path)
        self.assertNotContains(self.client.get(path), "data-cookie-auto")

    def test_cookie_return_rebuilds_only_approved_navigation_context(self):
        for route, query, expected in (
            ("accounts:login", "next=%2Fbilling%2F&gclid=secret", "?next=/billing/"),
            ("accounts:signup", "next=/app/&token=secret", "?next=/app/"),
            ("regions:select", "back=billing%3Aplans&code=secret", "?back=billing:plans"),
            ("regions:select", "back=admin:index", ""),
            ("regions:select", "back=billing:plans&back=home", ""),
            ("accounts:login", "next=//outside.example/", ""),
            ("accounts:login", "next=/billing/%3Fgclid%3Dsecret", ""),
            ("accounts:login", "next=/newsletter/unsubscribe/private-token/", ""),
            ("accounts:login", "next=/billing/&next=/app/", ""),
            ("billing:plans", "next=/app/", ""),
        ):
            with self.subTest(route=route, query=query):
                path = reverse(route)
                supplied = f"{path}?{query}"
                page = self.client.get(supplied)
                target = path + expected
                self.assertEqual(page.context["cookie_return_path"], target)
                dialog = page.content.decode().split('<dialog id="cookie-dialog"', 1)[1].split("</dialog>", 1)[0]
                self.assertIn(f'name="next" value="{target}"', dialog)
                self.assertNotIn("secret", dialog)
                self.assertNotIn("private-token", dialog)
                self.assertEqual(self.choose("reject", next=target).url, target)
                self.assertEqual(self.choose("reject", next=supplied).url, target)

    @override_settings(NEWSLETTER_ENABLED=True)
    def test_popup_never_obstructs_notices_or_forwards_tokens(self):
        for name in ("policy", "terms", "cookies", "preferences"):
            response = self.client.get(reverse(f"privacy:{name}"))
            self.assertNotContains(response, "data-cookie-auto")
            self.assertContains(response, 'id="cookie-dialog"')
        subscriber = prepare_subscription("visitor@example.org")
        links = [
            link("confirm", subscriber.consent_id, ""),
            link("unsubscribe", subscriber.consent_id, ""),
            reverse("account_confirm_email", args=["a-private-key"]),
            reverse("account_reset_password_from_key", args=["abc", "private-key"]),
        ]
        fallback = reverse("privacy:preferences")
        for path in links:
            with self.subTest(path=path):
                page = self.client.get(path)
                self.assertNotContains(page, "data-cookie-auto")
                self.assertEqual(page.context["cookie_return_path"], fallback)
                self.assertNotContains(page, f'name="next" value="{path}"')
                self.assertRedirects(self.choose("reject", next=path), fallback)
                self.client.cookies.clear()
        page = self.client.get("/?gclid=private-click&code=private-code")
        self.assertEqual(page.context["cookie_return_path"], "/")
        self.assertNotContains(page, "private-click")
        self.assertNotContains(page, "private-code")
        self.assertRedirects(self.choose("reject", next="/"), "/")

    def test_tampered_cookie_and_changed_notice_fail_closed(self):
        self.choose("accept")
        old_revision = revision()
        with self.settings(TRACK_SUBSCRIPTION_RENEWALS=True):
            page = self.client.get(reverse("home"))
            self.assertFalse(page.context["consent"].advertising)
            self.assertContains(page, "automatic renewals")
        with self.settings(META_CAPI_ENABLED=True):
            page = self.client.get(reverse("home"))
            self.assertFalse(page.context["consent"].advertising)
            self.assertContains(page, "data-cookie-auto")
            self.client.post(reverse("privacy:consent"), {"revision": old_revision, "action": "accept"})
            self.assertEqual(ConsentReceipt.objects.count(), 1)
        self.client.cookies[COOKIE] = self.client.cookies[COOKIE].value + "extra"
        self.assertFalse(self.client.get(reverse("home")).context["consent"].advertising)

    def test_consent_purpose_and_anonymous_withdrawal(self):
        self.choose(analytics="on")
        self.assertTrue(self.client.get(reverse("home")).context["consent"].analytics)
        self.assertFalse(self.client.get(reverse("home")).context["consent"].advertising)
        value = self.client.cookies[COOKIE].value
        self.choose("reject")
        self.client.cookies[COOKIE] = value
        self.assertFalse(self.client.get(reverse("home")).context["consent"].analytics)

    def test_account_link_is_single_owner_and_can_be_withdrawn_from_another_device(self):
        self.choose(advertising="on")
        receipt = ConsentReceipt.objects.get()
        first = User.objects.create_user("first", "first@example.org")
        other = User.objects.create_user("other", "other@example.org")
        request = RequestFactory().get("/")
        request.COOKIES = {COOKIE: self.client.cookies[COOKIE].value}
        request.user = first
        linked = link_consent(request, first)
        self.assertEqual(linked.id, receipt.pk)
        with self.assertNumQueries(0):
            self.assertTrue(current_consent(request).advertising)
        self.assertFalse(link_consent(request, other).advertising)
        anonymous = self.client.get(reverse("home"))
        self.assertTrue(anonymous.context["consent"].decided)
        self.assertIsNone(anonymous.context["consent"].id)
        self.assertFalse(anonymous.context["consent"].advertising)
        self.assertTrue(matches_receipt(anonymous.wsgi_request, receipt.pk))
        self.assertFalse(matches_receipt(Client().get(reverse("home")).wsgi_request, receipt.pk))
        self.assertTrue(can_track(first.pk, receipt.pk))
        self.assertFalse(can_track(other.pk, receipt.pk))
        self.assertFalse(can_track(first.pk, "not-a-receipt"))
        with self.settings(GOOGLE_ADS_ENABLED=False):
            self.assertFalse(can_track(first.pk, receipt.pk))
        device = Client()
        device.force_login(first)
        device.post(reverse("privacy:consent"), {"action": "reject"})
        self.assertFalse(can_track(first.pk, receipt.pk))

    def test_withdrawal_still_available_while_features_temporarily_disabled(self):
        self.choose("accept")
        value = self.client.cookies[COOKIE].value
        with self.settings(ANALYTICS_ENABLED=False, ADVERTISING_ENABLED=False):
            self.assertContains(
                self.client.get(reverse("privacy:preferences")), "Reject optional"
            )
            self.choose("reject")
        self.client.cookies[COOKIE] = value
        self.assertFalse(self.client.get(reverse("home")).context["consent"].advertising)

    def test_expired_receipt_is_ignored(self):
        self.choose("accept")
        ConsentReceipt.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertFalse(self.client.get(reverse("home")).context["consent"].advertising)

    @override_settings(
        SITE_URL="https://app.example.org", DEBUG=False, STRIPE_LIVE_MODE=True,
        GOOGLE_ADS_CUSTOMER_ID="1234567890", GOOGLE_ADS_SIGNUP_ACTION_ID="123",
        GOOGLE_ADS_PURCHASE_ACTION_ID="456", META_CAPI_ENABLED=True, META_PIXEL_ID="999",
    )
    def test_destination_or_deployment_change_discards_old_queue(self):
        owner = User.objects.create_user("reader", "reader@example.org")
        self.client.force_login(owner)
        self.choose("accept")
        receipt = ConsentReceipt.objects.get()
        self.assertTrue(can_track(owner.pk, receipt.pk))
        with self.settings(GOOGLE_OAUTH_CLIENT_SECRET="rotated", META_CAPI_ACCESS_TOKEN="rotated"):
            self.assertEqual(revision(), receipt.revision)
        with self.settings(DEBUG=True):
            self.assertFalse(can_track(owner.pk, receipt.pk))
        providers = Mock()
        for key, value in (
            ("GOOGLE_ADS_CUSTOMER_ID", "9876543210"),
            ("GOOGLE_ADS_SIGNUP_ACTION_ID", "111"),
            ("GOOGLE_ADS_PURCHASE_ACTION_ID", "222"),
            ("META_PIXEL_ID", "333"),
            ("SITE_URL", "https://other.example.org"),
            ("STRIPE_LIVE_MODE", False),
        ):
            item = Conversion.objects.create(
                id=key, consent=receipt, occurred_at=timezone.now(), payload={},
                provider=Conversion.Provider.META if key == "META_PIXEL_ID" else Conversion.Provider.GOOGLE,
                kind=Conversion.Kind.SIGNUP,
            )
            with self.subTest(key=key), self.settings(**{key: value}):
                self.assertFalse(self.client.get(reverse("home")).context["consent"].advertising)
                self.assertEqual(deliver(item, providers), "discarded")
                self.assertFalse(Conversion.objects.filter(pk=item.pk).exists())
        providers.send.assert_not_called()


@override_settings(
    PRIVACY_CONTACT_EMAIL="operator@example.org",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                        "LOCATION": "privacy-tests"}},
)
class ErasureTests(TestCase):
    password = "dummy private test 579355"

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("member", "member@example.org", self.password)
        EmailAddress.objects.create(user=self.user, email=self.user.email, primary=True, verified=True)
        self.reviewer = User.objects.create_superuser("operator", "reviewer@example.org", self.password)
        self.path = reverse("privacy:erase")

    def test_request_requires_signed_in_reauthentication_and_post(self):
        data = {"confirm": "on", "action": "request"}
        self.assertEqual(self.client.post(self.path, data).status_code, 302)
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.path), "Request deletion")
        self.assertFalse(ErasureRequest.objects.exists())
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(self.path, data).status_code, 403)
        challenge = self.client.post(self.path, data)
        self.assertTrue(challenge.url.startswith(reverse("account_reauthenticate")))
        self.assertFalse(ErasureRequest.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(challenge.url, {"password": self.password})
        self.assertRedirects(response, self.path)
        case = ErasureRequest.objects.get()
        self.assertEqual(case.user_id, self.user.pk)
        self.assertEqual(len(mail.outbox), 2)
        self.assertNotIn(self.user.email, mail.outbox[-1].body)
        self.assertEqual(open_request(self.user).pk, case.pk)
        self.assertEqual(len(mail.outbox), 2)
        self.assertRedirects(self.client.post(self.path, {"action": "withdraw"}), self.path)
        case.refresh_from_db()
        self.assertEqual(case.state, State.WITHDRAWN)
        self.assertIsNone(case.user_id)
        self.assertFalse(resolve(case.pk, self.reviewer, State.ERASED))
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_billing_hold_and_permission_checks_fail_closed(self):
        case = open_request(self.user)
        billing = BillingAccount.objects.create(user=self.user, live=False, status="active")
        self.client.force_login(self.user)
        path = reverse("privacy:review", args=[case.pk])
        self.assertNotEqual(self.client.get(path).status_code, 200)
        self.client.force_login(self.reviewer)
        self.assertContains(self.client.get(path), "Review deletion")
        with self.assertRaises(ReviewBlocked):
            resolve(case.pk, self.reviewer, State.ERASED)
        case.refresh_from_db()
        self.assertEqual(case.state, State.PENDING)
        self.assertTrue(BillingAccount.objects.filter(pk=billing.pk).exists())

    def test_review_requires_explicit_checks_and_handles_retention(self):
        case = open_request(self.user)
        self.client.force_login(self.reviewer)
        path = reverse("privacy:review", args=[case.pk])
        challenge = self.client.post(path, {"outcome": State.DECLINED})
        self.assertTrue(challenge.url.startswith(reverse("account_reauthenticate")))
        self.client.post(challenge.url, {"password": self.password})
        case.refresh_from_db()
        self.assertEqual(case.state, State.PENDING)
        response = self.client.post(path, {
            "outcome": State.DECLINED, "verified": "on", "processors": "on", "communicated": "on",
        })
        self.assertRedirects(response, reverse("admin:privacy_erasurerequest_changelist"))
        case.refresh_from_db()
        self.assertEqual(case.state, State.DECLINED)
        self.assertIsNone(case.user_id)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_approved_erasure_is_atomic_and_only_targets_this_user(self):
        first, other = Client(), Client()
        first.force_login(self.user)
        other.force_login(self.reviewer)
        self.assertEqual(AccountSession.objects.filter(user=self.user).count(), 1)
        SavedPick.objects.create(user=self.user, key="trip")
        SavedPick.objects.create(user=self.reviewer, key="other")
        BillingAccount.objects.create(user=self.user, live=False)
        subscription = prepare_subscription(self.user.email)
        receipt = ConsentReceipt.objects.create(
            user=self.user, revision=revision(), advertising=True,
            expires_at=timezone.now() + timedelta(days=1),
        )
        case = open_request(self.user)
        receipt.refresh_from_db()
        self.assertIsNotNone(receipt.revoked_at)
        with patch("newsletter.privacy.erase_for_user", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                resolve(case.pk, self.reviewer, State.ERASED)
        self.assertTrue(BillingAccount.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(resolve(case.pk, self.reviewer, State.PARTIAL))
        self.assertFalse(resolve(case.pk, self.reviewer, State.PARTIAL))
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertFalse(EmailAddress.objects.exists())
        self.assertFalse(BillingAccount.objects.exists())
        self.assertFalse(ConsentReceipt.objects.exists())
        self.assertFalse(Session.objects.filter(pk=first.cookies["sessionid"].value).exists())
        self.assertTrue(Session.objects.filter(pk=other.cookies["sessionid"].value).exists())
        self.assertEqual(SavedPick.objects.get().user_id, self.reviewer.pk)
        subscription.refresh_from_db()
        self.assertEqual(subscription.status, Subscriber.Status.ERASED)
        self.assertEqual(subscription.email, "")
        case.refresh_from_db()
        self.assertIsNone(case.user_id)
        self.assertEqual(case.state, State.PARTIAL)
        self.assertEqual(len(mail.outbox), 1)

    def test_notification_failures_are_visible_without_logging_addresses(self):
        with patch("privacy.erasure.send_mail", side_effect=OSError("sensitive provider detail")):
            with self.assertLogs("privacy.erasure", level="ERROR") as captured:
                with self.captureOnCommitCallbacks(execute=True):
                    case = open_request(self.user)
        case.refresh_from_db()
        self.assertTrue(case.notification_failed)
        self.assertNotIn("sensitive provider detail", str(captured.output))
        self.assertNotIn(self.user.email, str(captured.output))
        self.assertTrue(withdraw_request(self.user))
        self.client.force_login(self.reviewer)
        path = reverse("privacy:review", args=[case.pk])
        self.assertContains(self.client.get(path), "Check notification delivery")
        challenge = self.client.post(path, {"notification_handled": "on"})
        self.assertTrue(challenge.url.startswith(reverse("account_reauthenticate")))
        self.client.post(challenge.url, {"password": self.password})
        case.refresh_from_db()
        self.assertFalse(case.notification_failed)
        self.assertEqual(case.state, State.WITHDRAWN)


class PrivacyRetentionTests(TestCase):
    def test_preview_then_prune_preserves_live_records_and_follow_up(self):
        now = timezone.now()
        old = now - timedelta(days=91)
        expired = ConsentReceipt.objects.create(revision=revision(), expires_at=old)
        active = ConsentReceipt.objects.create(revision=revision(), expires_at=now + timedelta(days=1))
        pending = ErasureRequest.objects.create(user=User.objects.create_user("open"), requested_at=old)
        closed = ErasureRequest.objects.create(state=State.ERASED, closed_at=old)
        recent = ErasureRequest.objects.create(state=State.PARTIAL, closed_at=now)
        failed = ErasureRequest.objects.create(
            state=State.WITHDRAWN, closed_at=old, notification_failed=True,
        )
        output = StringIO()
        call_command("prune_privacy", stdout=output)
        self.assertIn("Would delete 1 privacy.ConsentReceipt", output.getvalue())
        self.assertIn("Would delete 1 privacy.ErasureRequest", output.getvalue())
        self.assertTrue(ConsentReceipt.objects.filter(pk=expired.pk).exists())
        self.assertTrue(ErasureRequest.objects.filter(pk=closed.pk).exists())
        with self.assertRaises(CommandError):
            call_command("prune_privacy", apply=True, closed_days=0, stdout=output)
        for _ in range(2):
            call_command("prune_privacy", apply=True, stdout=output)
        self.assertEqual(ConsentReceipt.objects.get().pk, active.pk)
        self.assertCountEqual(ErasureRequest.objects.all(), [pending, recent, failed])
