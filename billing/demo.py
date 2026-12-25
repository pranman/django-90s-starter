"""Example monthly prices in minor units, for local previews and Stripe test mode."""

from django.conf import settings

PRODUCT_NAME = "Dial-up Pro"
MONTHLY_PRICES = {"GBP": 999, "USD": 1299, "EUR": 1199}
_SYMBOLS = {"GBP": "£", "USD": "US$", "EUR": "€"}


def enabled():
    """Never display sample prices alongside even a partial Stripe setup."""
    return settings.BILLING_DEMO_ENABLED and not any((
        settings.STRIPE_LIVE_MODE, settings.STRIPE_SECRET_KEY, settings.STRIPE_WEBHOOK_SECRET,
        settings.STRIPE_PRICE_ID, settings.STRIPE_PRICES,
    ))


def formatted_monthly_price(currency):
    if currency not in MONTHLY_PRICES:
        return ""
    major, minor = divmod(MONTHLY_PRICES[currency], 100)
    return f"{_SYMBOLS[currency]}{major}.{minor:02d}"
