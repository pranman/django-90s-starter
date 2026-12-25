"""Configuration boundaries and local setup invariants."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from bootstrap import create_local_settings
from config import environment


class LocalSetupTests(SimpleTestCase):
    def test_private_unique_settings_are_never_overwritten(self):
        with TemporaryDirectory() as directory:
            first, second = (Path(directory) / name for name in ("one", "two"))
            create_local_settings(first)
            create_local_settings(second)
            if os.name != "nt":
                self.assertEqual(first.stat().st_mode & 0o077, 0)
            # Keep generated secrets out of test output.
            self.assertTrue(first.read_bytes() != second.read_bytes())
            first.write_text("DJANGO_DEBUG=false", encoding="utf-8")
            create_local_settings(first)
            self.assertEqual(first.read_text(encoding="utf-8"), "DJANGO_DEBUG=false")


@patch.dict(os.environ, clear=True)
class EnvironmentTests(SimpleTestCase):
    def test_debug_and_forwarded_headers_are_opt_in(self):
        self.assertFalse(environment.flag("DJANGO_DEBUG"))
        self.assertFalse(environment.flag("DJANGO_TRUST_X_FORWARDED_PROTO"))
        os.environ["DJANGO_DEBUG"] = "perhaps"
        with self.assertRaises(ImproperlyConfigured):
            environment.flag("DJANGO_DEBUG")

    def test_fail_closed_without_production_services(self):
        with self.assertRaises(ImproperlyConfigured):
            environment.secret_key(False)
        with self.assertRaises(ImproperlyConfigured):
            environment.database(Path.cwd(), False)
        with self.assertRaises(ImproperlyConfigured):
            environment.cache(False, "https://app.example.org")
        with self.assertRaises(ImproperlyConfigured):
            environment.allowed_hosts(False)

    def test_pausing_campaigns_preserves_links_and_suppression_keys(self):
        django_key = "local-application-" * 5
        self.assertEqual(environment.newsletter_key(True, django_key), django_key)
        os.environ["NEWSLETTER_ENABLED"] = "false"
        for key in ("", "weak", "x" * 80, django_key):
            os.environ["NEWSLETTER_SIGNING_KEY"] = key
            with self.assertRaises(ImproperlyConfigured):
                environment.newsletter_key(False, django_key)
        os.environ["NEWSLETTER_SIGNING_KEY"] = "separate-test-key-" * 5
        self.assertEqual(
            environment.newsletter_key(False, django_key),
            environment.newsletter_key(False, "rotated-application-" * 5),
        )

    def test_origin_is_not_derived_from_untrusted_request_data(self):
        os.environ["DJANGO_DEV_PORT"] = "8801"
        self.assertEqual(environment.site_url(True, []), "http://127.0.0.1:8801")
        for value in (
            "http://example.org", "https://example.org/path", "https://x@example.org",
            "https://example.org#x", "https://other.example.org", "https://example.org:99999",
        ):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                os.environ["DJANGO_SITE_URL"] = value
                environment.site_url(False, ["example.org"])
        os.environ["DJANGO_SITE_URL"] = "https://example.org/"
        self.assertEqual(environment.site_url(False, ["example.org"]), "https://example.org")

    def test_production_defaults_to_verified_postgresql_tls(self):
        os.environ["DJANGO_DATABASE_URL"] = "postgresql://app@db.example.org/dbname"
        db = environment.database(Path.cwd(), False)
        self.assertEqual(db["OPTIONS"]["sslmode"], "verify-full")
        self.assertEqual(db["NAME"], "dbname")
        self.assertEqual(db["USER"], "app")

    def test_insecure_placeholders_are_rejected(self):
        os.environ.update(DJANGO_SECRET_KEY="a" * 80, DJANGO_ALLOWED_HOSTS="*")
        with self.assertRaises(ImproperlyConfigured):
            environment.allowed_hosts(False)
        with self.assertRaises(ImproperlyConfigured):
            environment.secret_key(False)

    def test_prices_are_unique_with_a_default_and_known_currency(self):
        os.environ["STRIPE_PRICES"] = "GBP:price_one,USD:price_two"
        self.assertEqual(environment.stripe_prices("GBP")["USD"], "price_two")
        for entries in ("GBP:price_a,USD:price_a", "GBP:price_a,ZZZ:price_b", "USD:price_a"):
            os.environ["STRIPE_PRICES"] = entries
            with self.assertRaises(ImproperlyConfigured):
                environment.stripe_prices("GBP")
        os.environ["DEFAULT_COUNTRY"] = "XX"
        with self.assertRaises(ImproperlyConfigured):
            environment.default_market()

    def test_live_billing_requires_production_and_complete_settings(self):
        for debug, live, key in ((True, True, "sk_live_x"), (True, False, "sk_live_x"),
                                 (False, True, "sk_test_x")):
            with self.assertRaises(ImproperlyConfigured):
                environment.check_stripe(debug, live, key, "whsec_x", {"USD": "price_x"})
        with self.assertRaises(ImproperlyConfigured):
            environment.check_stripe(False, True, "sk_live_x", "", {})


class AdminTests(TestCase):
    def test_staff_login_uses_account_policy_and_private_redirects(self):
        response = self.client.get(reverse("admin:login"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, reverse("accounts:login"))
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("private", response["Cache-Control"])
        self.assertIn("frame-ancestors 'none'", response["Content-Security-Policy"])
        self.assertEqual(response["Referrer-Policy"], "strict-origin")

    def test_ordinary_user_cannot_sign_in_as_staff(self):
        user = get_user_model().objects.create_user("reader", email="reader@example.org")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("admin:login")).status_code, 403)
