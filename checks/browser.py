"""Real browser checks on a disposable database, never the developer server."""

import os
import sys
from pathlib import Path

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from playwright.sync_api import expect, sync_playwright

from privacy.services import COOKIE


@override_settings(NEWSLETTER_ENABLED=True, ANALYTICS_ENABLED=False, ADVERTISING_ENABLED=False)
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
                for width, height in [(320, 568), (390, 844), (768, 860), (1280, 860)]:
                    with self.subTest(engine=engine, width=width):
                        context = browser.new_context(
                            viewport={"width": width, "height": height},
                            has_touch=width < 768,
                            reduced_motion="reduce",
                        )
                        try:
                            errors = []
                            page = self.local_page(context, errors)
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
                                if url == "/":
                                    self.first_visit(page, width, evidence, axe)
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
                self.no_javascript(browser)
                self.optional_controls(browser)
            finally:
                browser.close()

    def optional_controls(self, browser):
        page = browser.new_page()
        errors = []
        page.on("pageerror", errors.append)
        script = Path(__file__).resolve().parents[1] / "static/js/dialup.js"
        try:
            page.set_content('<html data-theme="host"><button data-mode hidden>Night</button>')
            page.add_script_tag(path=script)
            expect(page.locator("[data-mode]")).to_be_hidden()
            expect(page.locator("html")).to_have_attribute("data-theme", "host")
            self.assertFalse(errors)
            for control in ("", "data-mode", 'data-colour="night"'):
                with self.subTest(control=control):
                    button = f"<button {control}>Night</button>" if control else ""
                    page.set_content(
                        '<html data-theme="host"><div id="dialup"><div data-play hidden>'
                        f"{button}<button data-reset>Reset</button></div>"
                        "<div data-switches></div></div>"
                    )
                    page.add_script_tag(path=script)
                    expect(page.locator("html")).to_have_attribute("data-theme", "host")
                    if control:
                        night = page.get_by_role("button", name="Night")
                        night.click()
                        expect(night).to_have_attribute("aria-pressed", "true")
                        expect(page.locator("html")).to_have_attribute("data-theme", "night")
                    page.get_by_role("button", name="Reset").click()
                    expect(page.locator("html")).to_have_attribute(
                        "data-theme", "day" if control else "host"
                    )
                    self.assertFalse(errors)
        finally:
            page.close()

    def local_page(self, context, errors):
        def guard(route):
            request = route.request
            if request.url.startswith(self.live_server_url + "/") and (
                request.resource_type == "document"
                or request.url.startswith(self.live_server_url + "/static/")
            ):
                route.continue_()
            else:
                errors.append(f"Unexpected {request.resource_type} request")
                route.abort()

        context.route("**/*", guard)
        page = context.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None
        )
        return page

    def first_visit(self, page, width, evidence, axe):
        modal = page.get_by_role("dialog", name="Cookie settings")
        expect(modal).to_be_visible()
        self.assertTrue(
            modal.evaluate("""el => {
            const box = el.getBoundingClientRect();
            return el.matches('dialog:modal') && el.scrollWidth <= el.clientWidth
                && box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight;
        }""")
        )
        close = modal.get_by_role("button", name="Close cookie settings")
        expect(close).to_be_focused()
        essential = modal.locator(".cookie-option").filter(has_text="Essential")
        expect(essential).to_contain_text("Always on")
        expect(essential.get_by_role("checkbox")).to_have_count(0)
        analytics = modal.get_by_role("checkbox", name="Analytics")
        marketing = modal.get_by_role("checkbox", name="Marketing")
        expect(analytics).not_to_be_checked()
        expect(marketing).not_to_be_checked()
        if evidence:
            page.screenshot(path=Path(evidence) / f"cookies-{width}.png")
        if axe and width in (320, 390, 1280):
            self.audit(page, "Cookie dialog")

        # Dismissal discards edits without writing a decision.
        # macOS WebKit uses Option+Tab to include checkbox controls.
        webkit_mac = sys.platform == "darwin" and page.context.browser.browser_type.name == "webkit"
        page.keyboard.press("Alt+Tab" if webkit_mac else "Tab")
        expect(analytics).to_be_focused()
        page.keyboard.press("Space")
        expect(analytics).to_be_checked()
        page.keyboard.press("Escape")
        expect(modal).to_be_hidden()
        expect(page.get_by_role("main")).to_be_focused()
        self.assertNotIn(COOKIE, {cookie["name"] for cookie in page.context.cookies()})
        page.reload()
        expect(modal).to_be_visible()
        expect(analytics).not_to_be_checked()
        modal.get_by_role("button", name="Reject optional").click()
        expect(page.get_by_text("Cookie preferences saved.")).to_be_visible()
        page.reload()
        expect(modal).to_be_hidden()
        expect(page.locator("#main .notice")).to_have_count(0)

        # The footer opens the existing native dialog on the same document.
        footer = page.get_by_role("contentinfo").get_by_role("link", name="Cookie settings")
        expect(footer).to_have_attribute("aria-controls", "cookie-dialog")
        original = page.locator("dialog#cookie-dialog").element_handle()
        footer.click()
        expect(close).to_be_focused()
        self.assertTrue(original.evaluate("el => el.matches(':modal')"))
        expect(marketing).not_to_be_checked()
        marketing.check()
        close.click()
        expect(footer).to_be_focused()
        footer.press("Enter")
        expect(marketing).not_to_be_checked()
        page.keyboard.press("Escape")
        expect(footer).to_be_focused()
        page.goto(self.live_server_url + "/")
        expect(modal).to_be_hidden()
        header = page.get_by_role("banner")
        selector = header.get_by_role("link", name="Country & currency")
        expect(selector.locator(".region-flag, .region-emoji")).to_be_visible()
        self.assertTrue(
            selector.evaluate("""link => {
            const logo = document.querySelector('.wordmark').getBoundingClientRect();
            const box = link.getBoundingClientRect();
            return box.top < logo.bottom && logo.top < box.bottom;
        }"""),
            "Country selector wrapped below the brand",
        )

    def no_javascript(self, browser):
        context = browser.new_context(
            java_script_enabled=False, viewport={"width": 320, "height": 568}
        )
        try:
            errors = []
            page = self.local_page(context, errors)
            page.goto(self.live_server_url + "/")
            notice = page.get_by_role("complementary", name="Cookie choices")
            expect(notice).to_be_visible()
            expect(page.locator("#cookie-dialog")).to_be_hidden()
            notice.get_by_role("link", name="Cookie settings").click()
            main = page.get_by_role("main")
            expect(main.get_by_role("heading", name="Cookie settings")).to_be_visible()
            analytics = main.get_by_role("checkbox", name="Analytics")
            analytics.check()
            main.get_by_role("button", name="Save choices").click()
            expect(page.get_by_text("Cookie preferences saved.")).to_be_visible()
            page.goto(self.live_server_url + "/")
            expect(notice).to_have_count(0)
            page.get_by_role("contentinfo").get_by_role("link", name="Cookie settings").click()
            expect(analytics).to_be_checked()
            expect(main.get_by_role("checkbox", name="Marketing")).not_to_be_checked()
            self.assertFalse(errors)
        finally:
            context.close()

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
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

    def audit(self, page, url):
        issues = page.evaluate("""async () => {
            const result = await axe.run(document, {
                runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}
            });
            return result.violations.map(v => [v.id, v.nodes.map(n => n.target)]);
        }""")
        self.assertEqual(issues, [], url)
