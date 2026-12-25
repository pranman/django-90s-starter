"""Provision a fixed example catalogue only in the developer's Stripe sandbox."""
import re

import stripe
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from billing import services
from billing.demo import MONTHLY_PRICES, PRODUCT_NAME, formatted_monthly_price

# Stripe scopes IDs and lookup keys to the account/sandbox. These stay stable
# across local restarts, rotated API keys and expired idempotency records.
CATALOGUE = "django90s_dialup_pro_test_v1"
PRODUCT_ID = f"prod_{CATALOGUE}"
METADATA = {"django90s_demo": CATALOGUE}
LOOKUPS = {code: f"{CATALOGUE}_{code.lower()}" for code in MONTHLY_PRICES}
RECURRING = {"interval": "month", "interval_count": 1, "usage_type": "licensed"}


def _rows(page):
    result = page.to_dict()
    if result.get("has_more") is not False or not isinstance(result.get("data"), list):
        raise CommandError("Incomplete Stripe catalogue response. Check the sandbox.")
    return result["data"]


def _managed(obj, kind):
    return (
        obj.get("object") == kind
        and obj.get("livemode") is False
        and obj.get("active") is True
        and obj.get("metadata") == METADATA
    )


def _check_product(product):
    if not (
        _managed(product, "product")
        and product.get("id") == PRODUCT_ID
        and product.get("name") == PRODUCT_NAME
    ):
        raise CommandError("Conflicting Stripe test product. Check the sandbox.")


def _check_price(price, code):
    recurring = price.get("recurring") or {}
    if not (
        code in MONTHLY_PRICES
        and _managed(price, "price")
        and re.fullmatch(r"price_[a-zA-Z0-9_]+", price.get("id") or "")
        and price.get("product") == PRODUCT_ID
        and price.get("lookup_key") == LOOKUPS[code]
        and price.get("currency") == code.lower()
        and price.get("unit_amount") == MONTHLY_PRICES[code]
        # stripe-python decodes this JSON string to an exact Decimal.
        and price.get("unit_amount_decimal", price["unit_amount"]) == MONTHLY_PRICES[code]
        and price.get("type") == "recurring"
        and price.get("billing_scheme") == "per_unit"
        and price.get("transform_quantity") is None
        and recurring.get("trial_period_days") is None
        and all(recurring.get(k) == v for k, v in RECURRING.items())
    ):
        raise CommandError("Conflicting Stripe test price. Check the sandbox.")
    return price["id"]


def _price_ids(rows):
    ids = {}
    for price in rows:
        code = (price.get("currency") or "").upper()
        price_id = _check_price(price, code)
        if code in ids or price_id in ids.values():
            raise CommandError("Duplicate Stripe test prices. Check the sandbox.")
        ids[code] = price_id
    return ids


def _active_prices(api):
    return _price_ids(_rows(api.prices.list({"product": PRODUCT_ID, "active": True})))


def _provision(api):
    # Validate the whole catalogue before the first write, including archived
    # lookup keys. Never transfer a key or change an existing product or price.
    products = _rows(api.products.list({"ids": [PRODUCT_ID]}))
    if products:
        _check_product(products[0])
    filters = {"lookup_keys": list(LOOKUPS.values())}
    if len(products) > 1 or _rows(api.prices.list({**filters, "active": False})):
        raise CommandError("Duplicate product or archived test price. Check the sandbox.")

    ids = _price_ids(_rows(api.prices.list({**filters, "active": True})))
    if ids and not products:
        raise CommandError("Stripe test prices exist without the expected product.")
    # Also catch a price whose lookup key was removed or reassigned.
    if products and _active_prices(api) != ids:
        raise CommandError("Unexpected prices on the Stripe test product.")
    if any(ids.get(code) != value for code, value in settings.STRIPE_PRICES.items()):
        raise CommandError("Existing Stripe price settings conflict with this test catalogue.")

    if not products:
        product = api.products.create(
            {"id": PRODUCT_ID, "name": PRODUCT_NAME, "metadata": METADATA},
            options={"idempotency_key": PRODUCT_ID},
        )
        _check_product(product.to_dict())
    created = False
    for code, amount in MONTHLY_PRICES.items():
        if code not in ids:
            price = api.prices.create(
                {
                    "product": PRODUCT_ID, "metadata": METADATA, "lookup_key": LOOKUPS[code],
                    "currency": code.lower(), "unit_amount": amount, "recurring": RECURRING,
                },
                options={"idempotency_key": LOOKUPS[code]},
            )
            price_id = _check_price(price.to_dict(), code)
            if price_id in ids.values():
                raise CommandError("Duplicate Stripe test price ID.")
            ids[code] = price_id
            created = True
    # A retried v1 POST may replay an old response, even for an archived price.
    if created and _active_prices(api) != ids:
        raise CommandError("Stripe active prices changed during setup. Check the sandbox.")
    return ",".join(f"{code}:{ids[code]}" for code in MONTHLY_PRICES)


class Command(BaseCommand):
    help = "Preview Dial-up Pro offline. Pass --create to provision it in a Stripe sandbox."

    def add_arguments(self, parser):
        parser.allow_abbrev = False
        parser.add_argument("--create", action="store_true", help="Create missing test resources.")

    def handle(self, *args, **options):
        key = settings.STRIPE_SECRET_KEY or ""
        if settings.DEBUG is not True or settings.STRIPE_LIVE_MODE is not False:
            raise CommandError("Requires DJANGO_DEBUG=true and STRIPE_LIVE_MODE=false.")
        if (key or options["create"]) and not re.fullmatch(r"(sk|rk)_test_[a-zA-Z0-9]{16,}", key):
            raise CommandError("Set STRIPE_SECRET_KEY to a Stripe sandbox secret or restricted key.")
        if settings.DEFAULT_CURRENCY not in MONTHLY_PRICES:
            raise CommandError("Choose GBP, USD or EUR as DEFAULT_CURRENCY for this demo.")

        amounts = ", ".join(f"{code} {formatted_monthly_price(code)}" for code in MONTHLY_PRICES)
        self.stdout.write(f"{PRODUCT_NAME} per month (Stripe test mode) — {amounts}")
        if not options["create"]:
            self.stdout.write("Preview only. Use --create to provision missing test resources.")
            return
        try:
            mapping = _provision(services.stripe_api())
        except stripe.StripeError as exc:
            raise CommandError(
                f"Stripe test setup failed ({type(exc).__name__}). Check the sandbox and retry."
            ) from None
        self.stdout.write("Set this in .env, leave STRIPE_PRICE_ID blank and restart Django.")
        self.stdout.write(f"STRIPE_PRICES={mapping}")
