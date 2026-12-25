"""Remember only explicit preferences. Never infer residence from an IP address."""

import pycountry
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
    country = pycountry.countries.get(alpha_2=request.session.get("region_country", settings.DEFAULT_COUNTRY))
    if country is None:
        country = pycountry.countries.get(alpha_2=settings.DEFAULT_COUNTRY)
    currency = preferred_currency(request)
    return {
        "region_country": country.alpha_2,
        "region_country_name": country.name,
        "region_country_flag": country.flag,
        "region_currency": currency,
        "region_currency_name": pycountry.currencies.get(alpha_3=currency).name,
    }
