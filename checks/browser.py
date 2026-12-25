"""Real browser checks on a disposable database, never the developer server."""

import os
from pathlib import Path

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from playwright.sync_api import expect, sync_playwright


@override_settings(
    NEWSLETTER_ENABLED=True, ANALYTICS_ENABLED=False, ADVERTISING_ENABLED=False
)
class BrowserTests(StaticLiveServerTestCase):
    def test_responsive_pages(self):
        engine = os.environ.get("BROWSER", "chromium")
        evidence = os.environ.get("SCREENSHOTS")
        axe = os.environ.get("AXE_SCRIPT")
        with sync_playwright() as playwright:
            browser = getattr(playwright, engine).launch(
                channel=os.getenv("CHROME_CHANNEL") if engine == "chromium" else None
            )
            try:
                for width in (320, 390, 768, 1280):
                    with self.subTest(engine=engine, width=width):
                        context = browser.new_context(
                            viewport={"width": width, "height": 860},
                            has_touch=width < 768,
                            reduced_motion="reduce",
                        )
                        try:
                            page = context.new_page()
                            page.set_default_timeout(5000)
                            errors = []
                            page.on(
                                "pageerror", lambda error, errors=errors: errors.append(str(error))
                            )
                            page.on(
                                "response",
                                lambda r, errors=errors: (
                                    errors.append(f"{r.status} {r.url}")
                                    if r.status >= 400
                                    else None
                                ),
                            )
                            page.on(
                                "request",
                                lambda req, errors=errors: (
                                    errors.append("external request")
                                    if not req.url.startswith(
                                        self.live_server_url + "/"
                                    )
                                    else None
                                ),
                            )
                            if axe:
                                page.add_init_script(path=axe)
                            for url in [
                                "/",
                                "/accounts/login/",
                                "/accounts/signup/",
                                "/accounts/password/reset/",
                                "/region/",
                                "/billing/",
                                "/privacy/preferences/",
                                "/newsletter/",
                            ]:
                                response = page.goto(self.live_server_url + url)
                                self.assertEqual(response.status, 200, url)
                                self.assertTrue(
                                    page.evaluate(
                                        "document.documentElement.scrollWidth <= innerWidth"
                                    ),
                                    url,
                                )
                                if evidence and url == "/":
                                    page.screenshot(
                                        path=Path(evidence) / f"home-{width}.png",
                                        full_page=True,
                                    )
                                if axe and width in (390, 1280):
                                    self.audit(page, url)
                                if url == "/":
                                    self.playground(page)
                            self.assertFalse(errors)
                        finally:
                            context.close()
            finally:
                browser.close()

    def playground(self, page):
        page.get_by_role("button", name="Music", exact=True).click()
        expect(page.get_by_role("heading", name="Dummy")).to_be_visible()
        page.get_by_role("button", name="Next pick").click()
        expect(page.get_by_role("heading", name="Debut")).to_be_visible()
        page.get_by_label("Screen name").fill("Sam")
        page.get_by_label("Screen name").press("Enter")
        expect(page.locator("#greeting")).to_have_text("Hello, Sam!")
        page.get_by_role("button", name="Night", exact=True).click()
        expect(page.locator("html")).to_have_attribute("data-theme", "night")
        page.reload()
        expect(page.locator("html")).to_have_attribute("data-theme", "night")
        expect(page.locator("#greeting")).to_have_text("Hello, maker!")
        page.get_by_role("button", name="Reset", exact=True).click()
        expect(page.locator("html")).to_have_attribute("data-theme", "day")
        self.assertTrue(
            page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        )

    def audit(self, page, url):
        issues = page.evaluate("""async () => {
            const result = await axe.run(document, {
                runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}
            });
            return result.violations.map(v => [v.id, v.nodes.map(n => n.target)]);
        }""")
        self.assertEqual(issues, [], url)
