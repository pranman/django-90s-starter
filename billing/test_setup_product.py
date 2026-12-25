"""Exercise stripe-python's request and response handling without any network I/O."""
import json
from io import StringIO
from unittest.mock import patch
from urllib.parse import parse_qs

import stripe
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from .demo import formatted_monthly_price
from .management.commands.setup_test_product import LOOKUPS, METADATA, PRODUCT_ID

FAKE_KEY = "sk_test_" + "x" * 24
PRODUCT = {
    "object": "product", "id": PRODUCT_ID, "name": "Dial-up Pro",
    "active": True, "livemode": False, "metadata": METADATA,
}
MAPPING = "STRIPE_PRICES=GBP:price_gbp,USD:price_usd,EUR:price_eur"


def price(code, amount):
    return {
        "object": "price", "id": f"price_{code}", "product": PRODUCT_ID,
        "active": True, "livemode": False, "metadata": METADATA,
        "currency": code, "unit_amount": amount, "unit_amount_decimal": str(amount),
        "lookup_key": LOOKUPS[code.upper()],
        "type": "recurring", "billing_scheme": "per_unit",
        "transform_quantity": None, "custom_unit_amount": None,
        "recurring": {
            "interval": "month", "interval_count": 1, "usage_type": "licensed",
            "trial_period_days": None,
        },
    }


GBP, USD, EUR = price("gbp", 999), price("usd", 1299), price("eur", 1199)


def response(obj):
    return json.dumps(obj).encode(), 200, {}


def page(*rows):
    return response({"object": "list", "data": rows, "has_more": False})


@override_settings(
    DEBUG=True, DEFAULT_CURRENCY="GBP", STRIPE_LIVE_MODE=False, STRIPE_PRICES={},
    STRIPE_SECRET_KEY=FAKE_KEY, STRIPE_WEBHOOK_SECRET="",
)
class SetupProductTests(SimpleTestCase):
    def setUp(self):
        self.http = self.enterContext(patch.object(stripe.RequestsClient, "request_with_retries"))
        self.out = StringIO()

    def create(self, *responses):
        self.http.reset_mock()
        self.http.side_effect = responses
        self.out = StringIO()
        call_command("setup_test_product", "--create", stdout=self.out)

    def writes(self):
        return [call.args for call in self.http.call_args_list if call.args[0] != "get"]

    @override_settings(STRIPE_SECRET_KEY="")
    def test_default_preview_requires_no_credentials_or_database(self):
        call_command("setup_test_product", stdout=self.out)
        for value in ("Preview only", "Dial-up Pro", "£9.99", "US$12.99", "€11.99"):
            self.assertIn(value, self.out.getvalue())
        self.assertEqual(formatted_monthly_price("JPY"), "")
        self.assertNotIn("STRIPE_PRICES=", self.out.getvalue())
        self.http.assert_not_called()

    def test_abbreviated_create_cannot_provision(self):
        with self.assertRaises(CommandError):
            call_command("setup_test_product", "--crea", stdout=self.out)
        self.http.assert_not_called()

    def test_unsafe_settings_rejected_before_contacting_stripe(self):
        for values in (
            {"DEBUG": False}, {"STRIPE_LIVE_MODE": True}, {"DEFAULT_CURRENCY": "JPY"},
            {"STRIPE_SECRET_KEY": ""}, {"STRIPE_SECRET_KEY": "sk_test_REPLACE"},
            {"STRIPE_SECRET_KEY": "sk_live_" + "a" * 24}, {"STRIPE_SECRET_KEY": "rk_live_abc"},
            {"STRIPE_SECRET_KEY": "pk_test_" + "a" * 24}, {"STRIPE_SECRET_KEY": FAKE_KEY + "\n"},
        ):
            with self.subTest(values=values), self.settings(**values), self.assertRaises(CommandError):
                self.create()
            self.http.assert_not_called()

    def test_create_then_repeat_with_existing_ids(self):
        self.create(
            page(), page(), page(), *map(response, (PRODUCT, GBP, USD, EUR)),
            page(EUR, USD, GBP),
        )
        self.assertIn(MAPPING, self.out.getvalue())
        self.assertNotIn(FAKE_KEY, self.out.getvalue())
        product, *prices = self.writes()
        self.assertEqual(product[2]["Idempotency-Key"], PRODUCT_ID)
        self.assertEqual(parse_qs(product[3])["id"], [PRODUCT_ID])
        self.assertEqual(len(prices), 3)
        for request, expected in zip(prices, (GBP, USD, EUR), strict=True):
            data = parse_qs(request[3])
            self.assertEqual(request[2]["Idempotency-Key"], expected["lookup_key"])
            self.assertEqual(data["recurring[interval]"], ["month"])
            for key in ("currency", "product", "lookup_key", "unit_amount"):
                self.assertEqual(data[key], [str(expected[key])])
            self.assertNotIn("transfer_lookup_key", data)

        with self.settings(STRIPE_PRICES={"GBP": "price_gbp"}):
            self.create(page(PRODUCT), page(), page(EUR, GBP, USD), page(USD, EUR, GBP))
        self.assertIn(MAPPING, self.out.getvalue())
        self.assertFalse(self.writes())

    def test_partial_failure_then_retry_with_restricted_key(self):
        failure = stripe.APIConnectionError(FAKE_KEY)
        with self.assertRaises(CommandError) as caught:
            self.create(page(), page(), page(), response(PRODUCT), response(GBP), failure)
        self.assertNotIn(FAKE_KEY, str(caught.exception) + self.out.getvalue())
        self.assertNotIn("STRIPE_PRICES=", self.out.getvalue())
        retry_key = self.writes()[-1][2]["Idempotency-Key"]
        with self.settings(STRIPE_SECRET_KEY="rk_test_" + "y" * 24):
            self.create(
                page(PRODUCT), page(), page(GBP), page(GBP), response(USD), response(EUR),
                page(USD, EUR, GBP),
            )
        self.assertEqual(len(self.writes()), 2)
        self.assertEqual(self.writes()[0][2]["Idempotency-Key"], retry_key)
        self.assertIn(MAPPING, self.out.getvalue())

    def test_replayed_creation_must_still_be_active_before_printing_config(self):
        # An archived price with a changed lookup key can disappear from the
        # initial queries while Stripe still replays its original create response.
        existing = page(GBP, USD)
        with self.assertRaises(CommandError):
            self.create(page(PRODUCT), page(), existing, existing, response(EUR), existing)
        self.assertNotIn("STRIPE_PRICES=", self.out.getvalue())
        self.assertEqual(len(self.writes()), 1)

    def test_sdk_decodes_decimal_strings_with_trailing_zeroes(self):
        rows = page({**GBP, "unit_amount_decimal": "999.000000000000"}, USD, EUR)
        self.create(page(PRODUCT), page(), rows, rows)
        self.assertIn(MAPPING, self.out.getvalue())
        self.assertFalse(self.writes())

    def test_conflicts_abort_before_creating_missing_prices(self):
        for changed in (
            {"livemode": True}, {"active": False}, {"currency": "usd"}, {"metadata": {}},
            {"unit_amount_decimal": "1199.5"}, {"unit_amount_decimal": "1199.000000000001"},
            {"currency": None},
            {"unit_amount": 1000}, {"product": "prod_other"}, {"type": "one_time"},
            {"lookup_key": LOOKUPS["USD"]}, {"transform_quantity": {"divide_by": 2}},
            {"recurring": {**EUR["recurring"], "interval": "year"}},
            {"recurring": {**EUR["recurring"], "interval_count": 2}},
            {"recurring": {**EUR["recurring"], "usage_type": "metered"}},
        ):
            with self.subTest(changed=changed), self.assertRaises(CommandError):
                self.create(page(PRODUCT), page(), page({**EUR, **changed}))
            self.assertFalse(self.writes())

    def test_unmanaged_product_archived_or_unkeyed_price_and_local_conflict(self):
        for responses in (
            (page({**PRODUCT, "livemode": True}),),
            (page({**PRODUCT, "metadata": {}}),),
            (page(PRODUCT), page({**EUR, "active": False})),
            (page(PRODUCT), page(), page(), page({**GBP, "lookup_key": None})),
            (page(), page(), page(GBP)),
            (page(PRODUCT), page(), page(GBP, GBP)),
        ):
            with self.subTest(responses=responses), self.assertRaises(CommandError):
                self.create(*responses)
            self.assertFalse(self.writes())
        with self.settings(STRIPE_PRICES={"GBP": "price_other"}), self.assertRaises(CommandError):
            self.create(page(), page(), page())
        self.assertFalse(self.writes())

    def test_invalid_create_response_stops_without_emitting_config(self):
        with self.assertRaises(CommandError):
            self.create(page(), page(), page(), response(PRODUCT), response({**GBP, "livemode": True}))
        self.assertNotIn("STRIPE_PRICES=", self.out.getvalue())
        self.assertEqual(len(self.writes()), 2)
