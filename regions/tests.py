import pycountry
from django.test import Client, TestCase, override_settings
from django.urls import reverse


@override_settings(DEFAULT_COUNTRY="GB", DEFAULT_CURRENCY="GBP", STRIPE_PRICES={})
class RegionTests(TestCase):
    def test_header_exposes_an_accessible_selector_before_navigation(self):
        with self.assertNumQueries(0):
            response = self.client.get(reverse("home"))
        self.assertContains(response, 'class="region-selector"', count=1)
        self.assertContains(response, 'class="region-flag" aria-hidden="true"')
        self.assertContains(response, "Country &amp; currency · GB / GBP · United Kingdom, Pound Sterling")
        self.assertContains(response, '<span>GB / GBP</span>')
        self.assertContains(response, f'href="{reverse("regions:select")}?back=home"')
        header = response.content.decode().split("</header>")[0]
        self.assertLess(header.index('class="region-selector"'), header.index("<nav"))

    def test_country_and_currency_are_independent_even_without_emoji_support(self):
        self.client.post(reverse("regions:select"), {"country": "NZ", "currency": "EUR"})
        response = self.client.get(reverse("home"))
        self.assertContains(response, "🇳🇿")
        self.assertContains(response, "<span>NZ / EUR</span>")
        self.assertContains(response, "Country &amp; currency · NZ / EUR · New Zealand, Euro")
        self.assertNotContains(response, "🇪🇺")
        self.client.post(reverse("regions:select"), {"country": "FR", "currency": "USD"})
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'class="region-flag"')
        self.assertContains(response, "<span>FR / USD</span>")

    def test_country_picker_supports_native_type_ahead_and_every_country(self):
        response = self.client.get(reverse("regions:select"))
        choices = dict(response.context["form"].fields["country"].choices)
        self.assertEqual(len(choices), len(pycountry.countries))
        self.assertEqual(choices["FR"], "France 🇫🇷")
        self.assertEqual(choices["GB"], "United Kingdom 🇬🇧")

    def test_session_bound_region_preferences(self):
        url = reverse("regions:select")
        original = self.client.get(url)
        self.assertContains(original, 'value="GB" selected')
        self.assertContains(original, 'value="GBP" selected')
        self.assertContains(original, "14 days")
        response = self.client.post(url, {"country": "IE", "currency": "EUR", "back": "billing:plans"})
        self.assertRedirects(response, reverse("billing:plans"), fetch_redirect_response=False)
        self.assertContains(self.client.get(url), 'value="IE" selected')
        self.assertContains(self.client.get(url), 'value="EUR" selected')
        self.assertContains(Client().get(url), 'value="GBP" selected')
        self.client.post(url, {"reset": "1"})
        self.assertNotIn("region_country", self.client.session)
        self.assertNotIn("region_currency", self.client.session)

    def test_only_recognised_values_and_safe_return_views(self):
        url = reverse("regions:select")
        for country, currency in (("XX", "GBP"), ("GB", "XYZ")):
            response = self.client.post(url, {"country": country, "currency": currency})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
            self.assertNotIn("region_currency", self.client.session)
        response = self.client.post(url, {"country": "GB", "currency": "USD", "back": "//evil.invalid"})
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertEqual(Client(enforce_csrf_checks=True).post(url).status_code, 403)

    @override_settings(STRIPE_PRICES={"GBP": "price_test", "JPY": "price_other"})
    def test_only_supported_currencies_show_when_prices_are_configured(self):
        url = reverse("regions:select")
        session = self.client.session
        session["region_currency"] = "USD"
        session.save()
        response = self.client.get(url)
        self.assertContains(response, 'value="JPY"')
        self.assertContains(response, 'value="GBP" selected')
        self.assertNotContains(response, 'value="USD"')
        self.assertTrue(self.client.post(url, {"country": "US", "currency": "USD"}).context["form"].errors)
