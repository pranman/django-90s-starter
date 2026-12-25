"""Exercise real signup and consent forms against a disposable Django instance."""

import os
import re
from unittest.mock import patch

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.db.models.signals import post_save
from django.test import override_settings
from playwright.sync_api import expect, sync_playwright

from marketing.models import Attribution, Conversion


@override_settings(
    NEWSLETTER_ENABLED=True,
    ANALYTICS_ENABLED=True,
    ADVERTISING_ENABLED=True,
    GOOGLE_ADS_ENABLED=True,
    META_CAPI_ENABLED=True,
    STRIPE_PRICES={},
    STRIPE_SECRET_KEY="",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class MemberJourneys(StaticLiveServerTestCase):
    """Run with manage.py test checks.journeys and the optional browser dependencies."""

    def test_member_journeys(self):
        engine = os.environ.get("BROWSER", "chromium")
        # Observe the live server's outbox without calling the ORM in Playwright's loop.
        self.events = []

        def record(sender, instance, created, **kwargs):
            if created:
                self.events.append(instance)

        post_save.connect(record, sender=Conversion)
        self.addCleanup(post_save.disconnect, record, sender=Conversion)
        with (
            self.settings(SITE_URL=self.live_server_url),
            patch(
                "requests.sessions.Session.request",
                side_effect=AssertionError("Unexpected provider request"),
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
                            self.journey(context, width)
                        finally:
                            context.close()
            finally:
                browser.close()
            outbound.assert_not_called()
        self.assertFalse(Conversion.objects.exists())
        self.assertFalse(Attribution.objects.exists())

    def journey(self, context, width):
        errors = []
        self.events.clear()

        def local_only(route):
            if route.request.url.startswith(self.live_server_url + "/"):
                route.continue_()
            else:
                errors.append("External request")
                route.abort()

        context.route("**/*", local_only)
        page = context.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
        email = f"reader-{width}@example.org"
        page.goto(self.live_server_url + "/")
        self.fits(page)
        modal = page.get_by_role("dialog", name="Cookie settings")
        expect(modal).to_be_visible()
        self.button(modal, "Accept all" if width == 320 else "Reject optional")
        expect(page.get_by_text("Cookie preferences saved.")).to_be_visible()
        page.goto(self.live_server_url + "/?gclid=Test.Click_id")
        expect(modal).to_be_hidden()
        region = page.get_by_role("banner").get_by_role("link", name="Country & currency")
        region.click()
        self.fits(page, "Country and currency")
        page.get_by_label("Country or territory").select_option("FR")
        page.get_by_label("Preferred currency").select_option("EUR")
        self.button(page, "Save preferences")
        expect(region).to_contain_text("FR / EUR")
        expect(region.locator(".region-flag")).to_be_visible()
        expect(region).to_have_accessible_name(re.compile("France, Euro"))
        self.newsletter(page, email)
        self.register(page, email, accepted=width == 320)
        self.workspace(page)
        self.preferences(page, width == 320)
        page.get_by_role("navigation").get_by_role("link", name="Account").click()
        self.button(page, "Sign out")
        expect(page.get_by_role("navigation").get_by_role("link", name="Sign in")).to_be_visible()
        page.goto(self.live_server_url + "/app/")
        self.fits(page, "Sign in")
        self.assertFalse(errors)

    def fits(self, page, heading=None):
        if heading:
            expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
        self.assertTrue(
            page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
            f"Horizontal overflow in {heading or 'form'}",
        )

    @staticmethod
    def button(page, name):
        page.get_by_role("button", name=name, exact=True).click()

    def mail_link(self, email, prefix):
        message = mail.outbox[-1]
        self.assertEqual(message.to, [email])
        link = re.search(re.escape(self.live_server_url + prefix) + r"\S+", message.body)
        self.assertIsNotNone(link, prefix)
        return link.group()

    def newsletter(self, page, email):
        page.get_by_label("Email address").fill(email)
        checkbox = page.locator("#newsletter").get_by_role("checkbox")
        expect(checkbox).not_to_be_checked()
        checkbox.check()
        self.button(page, "Send confirmation link")
        self.fits(page, "Check your inbox")
        page.goto(self.mail_link(email, "/newsletter/confirm/"))
        self.fits(page, "One last click")
        self.button(page, "Confirm subscription")
        self.fits(page, "You’re on the list!")
        page.goto(self.mail_link(email, "/newsletter/unsubscribe/"))
        self.button(page, "Unsubscribe")
        self.fits(page, "You’re off the list")
        page.get_by_role("link", name="Back home").click()

    def register(self, page, email, accepted):
        password = "sample guest passphrase 4392"
        page.get_by_role("link", name="Create account").click()
        self.fits(page, "Create an account")
        page.locator('[name="email"]').fill(email)
        for name in ["password1", "password2"]:
            page.locator(f'[name="{name}"]').fill(password)
        self.button(page, "Create account")
        self.fits(page, "Check your email")
        page.goto(self.mail_link(email, "/accounts/confirm-email/"))
        self.fits(page, "Verify your email")
        self.assertFalse(self.events)
        self.button(page, "Verify email")
        self.fits(page, "Sign in")
        providers = [Conversion.Provider.GOOGLE, Conversion.Provider.META] if accepted else []
        self.assertCountEqual([event.provider for event in self.events], providers)
        for event in self.events:
            self.assertEqual(event.kind, Conversion.Kind.SIGNUP)
            self.assertEqual(event.state, Conversion.State.READY)
            if event.provider == Conversion.Provider.GOOGLE:
                self.assertEqual(event.payload["adIdentifiers"], {"gclid": "Test.Click_id"})
        page.locator('[name="login"]').fill(email)
        page.locator('[name="password"]').fill(password)
        self.button(page, "Sign in")
        self.fits(page, "Your picks")

    def workspace(self, page):
        page.get_by_role("link", name="Explore apps").click()
        self.button(page, "Music")
        self.button(page, "Save pick")
        expect(page.get_by_text("Saved to your workspace.", exact=True)).to_be_visible()
        self.fits(page, "Dummy")
        self.button(page, "Remove Dummy")
        expect(page.get_by_text("You haven’t saved any picks yet.")).to_be_visible()
        expect(page.get_by_role("heading", name="Dummy")).to_have_count(0)
        page.goto(self.live_server_url + "/app/pro/")
        self.fits(page, "Choose your plan")
        page.get_by_role("navigation").get_by_role("link", name="Account").click()
        self.fits(page, "Your profile")
        first_name = page.locator('[name="first_name"]')
        first_name.fill("Alex")
        self.button(page, "Save profile")
        # Only the redirected page has the confirmation. Both pages have the same URL and input.
        saved = page.get_by_text("Profile saved.", exact=True)
        expect(saved).to_be_visible()
        page.reload()
        expect(saved).to_have_count(0)
        expect(first_name).to_have_value("Alex")
        page.get_by_role("link", name="Request data deletion").click()
        self.fits(page, "Data deletion")

    def preferences(self, page, accepted):
        footer = page.get_by_role("contentinfo").get_by_role("link", name="Cookie settings")
        modal = page.get_by_role("dialog", name="Cookie settings")
        footer.click()
        expect(modal).to_be_visible()
        ads = modal.get_by_role("checkbox", name="Marketing")
        analytics = modal.get_by_role("checkbox", name="Analytics")
        expect(ads).to_be_checked(checked=accepted)
        expect(analytics).to_be_checked(checked=accepted)
        ads.check()
        analytics.uncheck()
        self.button(modal, "Save choices")
        expect(page.get_by_text("Cookie preferences saved.")).to_be_visible()
        page.reload()
        expect(modal).to_be_hidden()
        footer.click()
        expect(ads).to_be_checked()
        expect(analytics).not_to_be_checked()
        self.button(modal, "Reject optional")
        expect(page.get_by_text("Cookie preferences saved.")).to_be_visible()
        page.reload()
        expect(modal).to_be_hidden()
        footer.click()
        expect(ads).not_to_be_checked()
        expect(analytics).not_to_be_checked()
        self.button(modal, "Close cookie settings")
        expect(footer).to_be_focused()
