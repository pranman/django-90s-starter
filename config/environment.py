"""Validation shared by development and production settings."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port, validate_host


def required(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ImproperlyConfigured(f"{name} is required. See .env.example.")
    return value


def flag(name):
    value = os.environ.get(name, "false").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be true or false.")


def integer(name, default, minimum=0, maximum=None):
    try:
        number = int(os.environ.get(name, default))
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer.") from None
    if number < minimum or (maximum is not None and number > maximum):
        raise ImproperlyConfigured(f"{name} is out of range.")
    return number


def comma_list(name):
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


def secret_key(debug):
    key = required("DJANGO_SECRET_KEY")
    if not debug and (
        len(key) < 50 or len(set(key)) < 5 or key.startswith("django-insecure-")
    ):
        raise ImproperlyConfigured("Use a strong, unique DJANGO_SECRET_KEY for deployment.")
    return key


def newsletter_key(debug, django_key):
    """The same key must recognise old links and suppressions while sending is paused."""
    if debug:
        return os.environ.get("NEWSLETTER_SIGNING_KEY", "").strip() or django_key
    key = required("NEWSLETTER_SIGNING_KEY")
    if len(key) < 50 or len(set(key)) < 5 or key == django_key or key.startswith("django-insecure-"):
        raise ImproperlyConfigured("Use a strong, independent NEWSLETTER_SIGNING_KEY.")
    return key


def allowed_hosts(debug):
    hosts = comma_list("DJANGO_ALLOWED_HOSTS")
    if not debug and not hosts:
        raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS is required in production.")
    for host in hosts:
        domain, port = split_domain_port(host)
        if not domain or port or domain == ".":
            raise ImproperlyConfigured(
                "DJANGO_ALLOWED_HOSTS must contain hostnames without ports or schemes."
            )
    return hosts


def origin(value, name, debug):
    """Validate trusted origins used in email, CSRF and Stripe redirects."""
    try:
        parsed = urlsplit(value)
        domain, _ = split_domain_port(parsed.netloc)
        if (
            domain
            and parsed.scheme in ({"http", "https"} if debug else {"https"})
            and parsed.port != 0
            and parsed.path in {"", "/"}
            and not any(c.isspace() or c in "?#" for c in value)
        ):
            return f"{parsed.scheme}://{parsed.netloc.lower()}"
    except ValueError:
        pass
    raise ImproperlyConfigured(f"{name} requires an origin like https://app.example.org.")


def site_url(debug, hosts):
    value = os.environ.get("DJANGO_SITE_URL", "").strip()
    if not value and debug:
        port = integer("DJANGO_DEV_PORT", 8000, 1, 65535)
        value = f"http://127.0.0.1:{port}"
    url = origin(value, "DJANGO_SITE_URL", debug)
    host, _ = split_domain_port(urlsplit(url).netloc)
    if (hosts or not debug) and not validate_host(host, hosts):
        raise ImproperlyConfigured("Allow the DJANGO_SITE_URL hostname in DJANGO_ALLOWED_HOSTS.")
    return url


def database(base_dir: Path, debug):
    url = os.environ.get("DJANGO_DATABASE_URL", "").strip()
    if not url and debug:
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": base_dir / os.environ.get("DJANGO_DB_PATH", "db.sqlite3"),
        }
    if not url.startswith(("postgresql://", "postgres://")):
        raise ImproperlyConfigured("Set DJANGO_DATABASE_URL to a PostgreSQL URL.")
    from psycopg import ProgrammingError
    from psycopg.conninfo import conninfo_to_dict

    try:
        params = conninfo_to_dict(url)
    except ProgrammingError:
        raise ImproperlyConfigured("Invalid DJANGO_DATABASE_URL.") from None
    if not params.get("dbname"):
        raise ImproperlyConfigured("Name the database in DJANGO_DATABASE_URL.")
    if not debug:
        params.setdefault("sslmode", "verify-full")
    params.setdefault("connect_timeout", "5")
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": params.pop("dbname"),
        "USER": params.pop("user", ""),
        "PASSWORD": params.pop("password", ""),
        "HOST": params.pop("host", ""),
        "PORT": params.pop("port", ""),
        "OPTIONS": params,
    }


def cache(debug, url):
    """Throttle requests across all workers in production."""
    location = os.environ.get("DJANGO_CACHE_URL", "").strip()
    if not location and debug:
        return {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    if not location.startswith(("redis://", "rediss://")):
        raise ImproperlyConfigured("DJANGO_CACHE_URL must point to a private Redis server.")
    return {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": location,
        "KEY_PREFIX": urlsplit(url).netloc,
        "OPTIONS": {"socket_connect_timeout": 3, "socket_timeout": 3},
    }


def default_market():
    import pycountry

    country = os.environ.get("DEFAULT_COUNTRY", "GB").strip().upper()
    currency = os.environ.get("DEFAULT_CURRENCY", "GBP").strip().upper()
    if not pycountry.countries.get(alpha_2=country):
        raise ImproperlyConfigured("DEFAULT_COUNTRY requires a two-letter ISO country code.")
    if not pycountry.currencies.get(alpha_3=currency):
        raise ImproperlyConfigured("DEFAULT_CURRENCY requires a three-letter ISO currency code.")
    return country, currency


def stripe_prices(default_currency):
    """Every advertised currency must have a distinct Stripe price."""
    import pycountry

    prices = {}
    for pair in comma_list("STRIPE_PRICES"):
        code, _, price = pair.partition(":")
        code, price = code.strip().upper(), price.strip()
        if (
            pycountry.currencies.get(alpha_3=code) is None
            or not price.startswith("price_")
            or code in prices
            or price in prices.values()
        ):
            raise ImproperlyConfigured("STRIPE_PRICES must list unique ISO:price_id entries.")
        prices[code] = price
    fallback = os.environ.get("STRIPE_PRICE_ID", "").strip()
    if fallback:
        if (
            not fallback.startswith("price_")
            or prices.get(default_currency, fallback) != fallback
            or (default_currency not in prices and fallback in prices.values())
        ):
            raise ImproperlyConfigured("STRIPE_PRICE_ID conflicts with STRIPE_PRICES.")
        prices[default_currency] = fallback
    if prices and default_currency not in prices:
        raise ImproperlyConfigured("Include DEFAULT_CURRENCY in STRIPE_PRICES.")
    return prices


def check_stripe(debug, live, secret, webhook, prices):
    if live and (debug or not secret or not prices or not webhook):
        raise ImproperlyConfigured("Live Stripe requires production settings, keys and prices.")
    mode = "live" if live else "test"
    if secret and not secret.startswith((f"sk_{mode}_", f"rk_{mode}_")):
        raise ImproperlyConfigured("STRIPE_SECRET_KEY must match STRIPE_LIVE_MODE.")
    if webhook and not webhook.startswith("whsec_"):
        raise ImproperlyConfigured("Set STRIPE_WEBHOOK_SECRET to your endpoint signing secret.")
