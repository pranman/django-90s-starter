"""Remember only explicit preferences. Never infer residence from an IP address."""

from django.conf import settings


def available_currencies():
    if settings.STRIPE_PRICES:
        return tuple(settings.STRIPE_PRICES)
    # Let a new installation preview the selector without setting up Stripe.
    return tuple(dict.fromkeys((settings.DEFAULT_CURRENCY, "GBP", "USD", "EUR")))


def preferred_currency(request):
    code = request.session.get("region_currency")
    return code if code in available_currencies() else settings.DEFAULT_CURRENCY


def preferences(request):
    return {
        "region_country": request.session.get("region_country", settings.DEFAULT_COUNTRY),
        "region_currency": preferred_currency(request),
    }
