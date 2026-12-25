"""Example monthly prices in minor units, for local previews and Stripe test mode."""

PRODUCT_NAME = "Dial-up Pro"
MONTHLY_PRICES = {"GBP": 999, "USD": 1299, "EUR": 1199}
_SYMBOLS = {"GBP": "£", "USD": "US$", "EUR": "€"}


def formatted_monthly_price(currency):
    if currency not in MONTHLY_PRICES:
        return ""
    major, minor = divmod(MONTHLY_PRICES[currency], 100)
    return f"{_SYMBOLS[currency]}{major}.{minor:02d}"
