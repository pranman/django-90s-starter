"""Run the local checkout in a browser against a disposable Django database."""

import os
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from billing.models import BillingAccount, InvoicePaid, WebhookReceipt
from checks import browser
from marketing.models import Attribution, Conversion

PRICES = {"GBP": "£9.99", "USD": "US$12.99", "EUR": "€11.99"}


@override_settings(
    BILLING_DEMO_ENABLED=True,
    STRIPE_LIVE_MODE=False,
    STRIPE_SECRET_KEY="",
    STRIPE_WEBHOOK_SECRET="",
    STRIPE_PRICE_ID="",
    STRIPE_PRICES={},
    DEFAULT_CURRENCY="GBP",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class DemoCheckout(StaticLiveServerTestCase):
    def test_checkout(self):
        engine = os.getenv("BROWSER", "chromium")
        with (
            self.settings(SITE_URL=self.live_server_url),
            patch(
                "requests.sessions.Session.request", side_effect=AssertionError("External request")
            ) as outbound,
            sync_playwright() as playwright,
        ):
            client = getattr(playwright, engine).launch(
                channel=os.getenv("CHROME_CHANNEL") if engine == "chromium" else None
            )
            try:
                for width, height, currency in (
                    (320, 568, "USD"),
                    (390, 844, "GBP"),
                    (768, 860, "EUR"),
                    (1280, 860, "GBP"),
                ):
                    with self.subTest(engine=engine, width=width):
                        context = client.new_context(
                            viewport={"width": width, "height": height},
                            has_touch=width < 768,
                            reduced_motion="reduce",
                        )
                        try:
                            self.checkout(context, width, currency)
                        finally:
                            context.close()
            finally:
                client.close()
            outbound.assert_not_called()
        for model in (BillingAccount, InvoicePaid, WebhookReceipt, Conversion, Attribution):
            self.assertFalse(model.objects.exists(), model.__name__)

    def checkout(self, context, width, currency):
        errors = []
        page = browser.BrowserTests.local_page(self, context, errors)
        axe = os.getenv("AXE_SCRIPT") if width in (390, 1280) else None
        if axe:
            page.add_init_script(path=axe)
        plans = self.live_server_url + reverse("billing:plans")
        demo = self.live_server_url + reverse("billing:demo")
        main = page.get_by_role("main")
        prices = main.get_by_role("group", name="Monthly price")

        def activate(control):
            if width < 768:
                control.tap()
            else:
                control.click()

        def follow(name):
            activate(main.get_by_role("link", name=name, exact=True))

        def selected(code):
            expect(prices.locator('[aria-current="true"]')).to_have_text(f"{code} {PRICES[code]}")

        def check_screen(heading, step):
            expect(main.get_by_role("heading", name=heading, exact=True)).to_be_visible()
            expect(main.locator('input:not([type="hidden"]), textarea, iframe')).to_have_count(0)
            self.assertTrue(
                page.evaluate("document.documentElement.scrollWidth <= innerWidth"), step
            )
            if axe:
                browser.BrowserTests.audit(self, page, step)
            evidence = os.getenv("SCREENSHOTS")
            if evidence and width in (390, 1280):
                page.screenshot(
                    path=Path(evidence) / f"checkout-{step}-{width}.png", full_page=True
                )

        page.goto(plans)
        modal = page.get_by_role("dialog", name="Cookie settings")
        activate(modal.get_by_role("button", name="Reject optional"))
        expect(page.get_by_text("Cookie preferences saved.")).to_be_visible()
        selected("GBP")
        initial = "EUR" if currency == "USD" else "USD"
        activate(prices.get_by_role("link", name=initial))
        expect(page).to_have_url(f"{plans}?currency={initial}")
        selected(initial)
        follow("Try checkout")
        expect(page).to_have_url(f"{demo}?currency={initial}")
        selected(initial)
        activate(prices.get_by_role("link", name=currency))
        expect(page).to_have_url(f"{demo}?currency={currency}")
        selected(currency)
        total = main.locator(".demo-total")
        expected = f"Monthly total ({currency}) {PRICES[currency]}"
        expect(total).to_have_text(expected)
        check_screen("Review your subscription", "review")
        follow("Cancel")
        expect(page).to_have_url(f"{plans}?currency={currency}")
        selected(currency)
        check_screen("Choose your plan", "plans")
        follow("Try checkout")
        expect(page).to_have_url(f"{demo}?currency={currency}")
        expect(total).to_have_text(expected)
        with page.expect_request(demo) as submitted:
            activate(main.get_by_role("button", name="Simulate payment"))
        self.assertEqual(submitted.value.method, "POST")
        fields = parse_qs(submitted.value.post_data, keep_blank_values=True)
        self.assertTrue(fields.pop("csrfmiddlewaretoken"))
        self.assertEqual(fields, {"action": ["simulate"], "currency": [currency]})
        check_screen("Payment simulated", "success")
        expect(total).to_have_text(expected)
        follow("Try again")
        expect(page).to_have_url(f"{demo}?currency={currency}")
        selected(currency)
        activate(main.get_by_role("button", name="Simulate payment"))
        follow("Back to plans")
        expect(page).to_have_url(f"{plans}?currency={currency}")
        selected(currency)
        page.wait_for_load_state()
        self.assertEqual(errors, [])
