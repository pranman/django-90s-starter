"""Exercise newsletter approval in the real admin using only local previews."""

import os
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from newsletter import consent
from newsletter.models import Delivery


@override_settings(
    NEWSLETTER_ENABLED=True,
    DEFAULT_FROM_EMAIL="news-and-recommendations@community-newsletter.example.org",
    NEWSLETTER_SENDER_ADDRESS="https://example.org/membership/newsletters/feedback-and-mailing-address",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class StaffJourneys(StaticLiveServerTestCase):
    def test_draft_preview_and_queue(self):
        editor = get_user_model().objects.create_user("editor", is_staff=True)
        editor.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="newsletter",
                codename__in=["add_campaign", "change_campaign", "view_campaign", "send_campaign"],
            )
        )
        self.client.force_login(editor)
        session = self.client.cookies[settings.SESSION_COOKIE_NAME]
        member = consent.prepare_subscription("reader@example.org")
        consent.confirm_subscription(member.consent_id)
        consent.prepare_subscription("pending@example.org")
        engine = os.getenv("BROWSER", "chromium")
        with (
            self.settings(SITE_URL=self.live_server_url),
            patch(
                "requests.sessions.Session.request", side_effect=AssertionError("External request")
            ) as outbound,
            sync_playwright() as playwright,
        ):
            browser = getattr(playwright, engine).launch(
                channel=os.getenv("CHROME_CHANNEL") if engine == "chromium" else None
            )
            try:
                for width in (320, 1280):
                    with self.subTest(engine=engine, width=width):
                        context = browser.new_context(
                            viewport={"width": width, "height": 860},
                            has_touch=width == 320,
                            reduced_motion="reduce",
                        )
                        try:
                            context.add_cookies(
                                [
                                    {
                                        "name": session.key,
                                        "value": session.value,
                                        "url": self.live_server_url,
                                    }
                                ]
                            )
                            self.approve(context.new_page(), width)
                        finally:
                            context.close()
            finally:
                browser.close()
            outbound.assert_not_called()
        self.assertFalse(mail.outbox)
        self.assertEqual(Delivery.objects.count(), 2)
        self.assertEqual(
            Delivery.objects.filter(
                campaign__queued_by=editor,
                campaign__preview_only=True,
                subscriber=member,
                status=Delivery.Status.READY,
            ).count(),
            2,
        )

    def approve(self, page, width):
        errors = []

        def local_only(route):
            if route.request.url.startswith(self.live_server_url + "/"):
                route.continue_()
            else:
                errors.append("External request")
                route.abort()

        def check_layout(step):
            overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            if overflow > 0:
                errors.append(f"{step} overflows by {overflow}px")
            clipped = page.locator(
                "#content-main .readonly, #content-main .form-row, #content-main h2"
            ).evaluate_all("items => items.some(e => e.scrollWidth > e.clientWidth + 1)")
            if clipped:
                errors.append(f"{step} has clipped fields")

        def console_error(message):
            # Chrome blocks Django's popup teardown handler. This form has no popups.
            if (
                message.location["url"].endswith("/admin/js/admin/RelatedObjectLookups.js")
                and message.text
                == "Permissions policy violation: unload is not allowed in this document."
            ):
                return
            if message.type == "error":
                errors.append(message.text)

        page.route("**/*", local_only)
        page.set_default_timeout(6000)
        page.on("console", console_error)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
        page.goto(self.live_server_url + reverse("admin:newsletter_campaign_add"))
        check_layout("Add campaign")
        subject = f"Weekend playlist {width} " + "DialUp" * 20
        page.get_by_label("Subject:").fill(subject)
        body = page.get_by_label("Body:")
        body.fill("First draft")
        save = page.get_by_role("button", name="Save and continue editing")
        save.click()
        review = page.get_by_role("link", name="Review saved draft")
        expect(review).to_be_visible()
        check_layout("Edit draft")
        body.fill(
            "This week's picks\n<Play> & listen\nhttps://example.org/releases/?track="
            + "playlist" * 20
        )
        save.click()
        review.click()
        expect(page.get_by_role("heading", name=subject)).to_be_visible()
        preview = page.locator("#content-main")
        expect(preview).to_contain_text("<Play> & listen")
        expect(preview).to_contain_text("Unsubscribe")
        expect(preview).not_to_contain_text("reader@example.org")
        check_layout("Review draft")
        approve = page.get_by_role(
            "checkbox", name="I approve this version for all 1 confirmed subscriber"
        )
        expect(approve).not_to_be_checked()
        approve.check()
        page.get_by_role("button", name="Queue local preview").click()
        expect(page.get_by_text("Queued 1 delivery for the newsletter worker.")).to_be_visible()
        expect(page.get_by_text("Queued (1)", exact=True)).to_be_visible()
        expect(review).to_have_count(0)
        expect(save).to_have_count(0)
        check_layout("Queued campaign")
        self.assertEqual(errors, [])
