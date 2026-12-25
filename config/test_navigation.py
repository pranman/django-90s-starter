"""Exercise a downstream app without installing a sample product in the starter."""

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import include, path, reverse
from django.views.generic import TemplateView

from .navigation import page_path

page = TemplateView.as_view(template_name="base.html")
planner = [
    path("", page, name="index"),
    path("<slug:token>/", page, name="shared"),
]
urlpatterns = [
    path("planner/", include((planner, "planner"))),
    path("", include("config.urls")),
]


@override_settings(ROOT_URLCONF=__name__, DEFAULT_COUNTRY="GB", DEFAULT_CURRENCY="GBP", STRIPE_PRICES={})
class AppPageTests(TestCase):
    @override_settings(
        BILLING_DEMO_ENABLED=True, STRIPE_LIVE_MODE=False, STRIPE_PRICE_ID="",
        STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="", STRIPE_PRICES={},
    )
    def test_checkout_keeps_only_an_explicit_demo_currency_across_cookie_choices(self):
        demo = reverse("billing:demo")
        for name in ("billing:plans", "billing:demo"):
            path = reverse(name)
            safe = f"{path}?currency=EUR"
            page = self.client.get(safe + "&gclid=ignore")
            self.assertEqual(page.context["cookie_return_path"], safe)
            for extra, target in (("&token=ignore", safe), ("&currency=USD", path)):
                result = self.client.post(reverse("privacy:consent"), {
                    "action": "reject", "next": safe + extra,
                })
                self.assertEqual(result.url, target)
        response = self.client.post(reverse("regions:select"), {
            "back": "billing:demo", "country": "US", "currency": "USD",
        })
        self.assertRedirects(response, demo)
        self.assertContains(self.client.get(demo), "US$12.99")
        with self.settings(BILLING_DEMO_ENABLED=False):
            self.assertIsNone(page_path("billing:demo"))
            plans = reverse("billing:plans")
            self.assertEqual(self.client.get(plans + "?currency=EUR").context["cookie_return_path"], plans)

    def test_one_setting_registers_a_public_page_for_every_return_flow(self):
        planner_path = reverse("planner:index")
        initial = self.client.get(planner_path)
        self.assertNotContains(initial, "data-cookie-auto")
        self.assertEqual(initial.context["cookie_return_path"], reverse("privacy:preferences"))
        with self.settings(APP_PAGE_NAMES=(*settings.APP_PAGE_NAMES, "planner:index")):
            page = self.client.get(planner_path + "?gclid=discard")
            self.assertContains(page, "data-cookie-auto")
            self.assertEqual(page.context["cookie_return_path"], planner_path)
            login = reverse("accounts:login") + "?next=" + planner_path
            region = reverse("regions:select") + "?back=planner:index"
            for target in (planner_path, login, region):
                context = self.client.get(target).context
                self.assertEqual(context["cookie_return_path"], target)
                response = self.client.post(
                    reverse("privacy:consent"), {"action": "reject", "next": target}
                )
                self.assertEqual(response.url, target)
            self.assertEqual(self.client.get(region).context["back"], "planner:index")
            response = self.client.post(
                reverse("regions:select"), {"back": "planner:index", "country": "GB", "currency": "GBP"}
            )
            self.assertRedirects(response, planner_path)
        self.assertIsNone(page_path("planner:index"))

    @override_settings(APP_PAGE_NAMES=("home", "missing:index", "planner:shared", "//external.invalid"))
    def test_stale_invalid_or_parameterised_entries_cannot_break_navigation(self):
        login = reverse("accounts:login")
        plans = login + "?next=" + reverse("billing:plans")
        self.assertEqual(self.client.get(plans).context["cookie_return_path"], plans)
        private = reverse("planner:shared", args=["private-token"])
        page = self.client.get(private)
        self.assertNotContains(page, "data-cookie-auto")
        self.assertEqual(page.context["cookie_return_path"], reverse("privacy:preferences"))
        self.assertEqual(self.client.get(login, {"next": private}).context["cookie_return_path"], login)
        for invalid in ("missing:index", "planner:shared", "//external.invalid", private):
            self.assertIsNone(page_path(invalid))
            response = self.client.post(reverse("regions:select"), {"back": invalid, "reset": "1"})
            self.assertRedirects(response, reverse("home"))
