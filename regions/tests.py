from django.test import Client, TestCase, override_settings
from django.urls import reverse


@override_settings(DEFAULT_COUNTRY="GB", DEFAULT_CURRENCY="GBP", STRIPE_PRICES={})
class RegionTests(TestCase):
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
