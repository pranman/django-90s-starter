"""Shared Django settings. Only local development opts in to debug mode."""
import os
from pathlib import Path

from dotenv import load_dotenv

from accounts.settings import *  # noqa: F403

from . import environment

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False, interpolate=False)
from marketing.settings import *  # noqa: E402,F403

DEBUG = environment.flag("DJANGO_DEBUG")
SECRET_KEY = environment.secret_key(DEBUG)
ALLOWED_HOSTS = environment.allowed_hosts(DEBUG)
SITE_URL = environment.site_url(DEBUG, ALLOWED_HOSTS)
SITE_NAME = os.environ.get("DJANGO_SITE_NAME", "Django 90s")
CSRF_TRUSTED_ORIGINS = [
    environment.origin(value, "DJANGO_CSRF_TRUSTED_ORIGINS", DEBUG)
    for value in environment.comma_list("DJANGO_CSRF_TRUSTED_ORIGINS")
]

SECURE_SSL_REDIRECT = not DEBUG
SECURE_REFERRER_POLICY = "strict-origin"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
SECURE_HSTS_SECONDS = environment.integer("DJANGO_SECURE_HSTS_SECONDS", 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = environment.flag("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = environment.flag("DJANGO_SECURE_HSTS_PRELOAD")
if environment.flag("DJANGO_TRUST_X_FORWARDED_PROTO"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
ALLAUTH_TRUSTED_PROXY_COUNT = environment.integer("ALLAUTH_TRUSTED_PROXY_COUNT", 0)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "pages",
    "accounts",
    "allauth",
    "allauth.account",
    "billing",
    "regions",
    "newsletter",
    "privacy",
    "marketing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.BrowserSecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "marketing.middleware.AttributionMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
# Add parameter-free GET pages such as "planner:index" here for the cookie
# dialog and safe returns from sign-in and the country/currency selector.
APP_PAGE_NAMES = ("home", "workspace", "pro")
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "config.context_processors.site",
                "regions.context.preferences",
                "privacy.context_processors.consent",
            ],
        },
    },
]

DATABASES = {"default": environment.database(BASE_DIR, DEBUG)}
CACHES = {"default": environment.cache(DEBUG, SITE_URL)}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
if not DEBUG:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
    }

RESEND_API_KEY = ""
RESEND_WEBHOOK_SECRET = os.environ.get("RESEND_WEBHOOK_SECRET", "").strip()
NEWSLETTER_ENABLED = environment.flag("NEWSLETTER_ENABLED") if "NEWSLETTER_ENABLED" in os.environ else DEBUG
NEWSLETTER_SIGNING_KEY = environment.newsletter_key(DEBUG, SECRET_KEY)
NEWSLETTER_SENDER_ADDRESS = os.environ.get("NEWSLETTER_SENDER_ADDRESS", "").strip()
if DEBUG:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
    DEFAULT_FROM_EMAIL = "no-reply@example.invalid"
    if environment.flag("DJANGO_DEV_FILE_MAIL"):
        EMAIL_FILE_PATH = BASE_DIR / ".local-mail"
        EMAIL_FILE_PATH.mkdir(mode=0o700, exist_ok=True)
        EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
else:
    EMAIL_BACKEND = "newsletter.mail.ResendBackend"
    DEFAULT_FROM_EMAIL = environment.required("DJANGO_DEFAULT_FROM_EMAIL")
    RESEND_API_KEY = environment.required("RESEND_API_KEY")
    if NEWSLETTER_ENABLED:
        environment.required("RESEND_WEBHOOK_SECRET")
        environment.required("NEWSLETTER_SENDER_ADDRESS")

DEFAULT_COUNTRY, DEFAULT_CURRENCY = environment.default_market()
STRIPE_PRICES = environment.stripe_prices(DEFAULT_CURRENCY)
STRIPE_PRICE_ID = STRIPE_PRICES.get(DEFAULT_CURRENCY, "")
STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "").strip()
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
STRIPE_LIVE_MODE = environment.flag("STRIPE_LIVE_MODE")
environment.check_stripe(DEBUG, STRIPE_LIVE_MODE, STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, STRIPE_PRICES)

# A local walkthrough must never compete with a configured Stripe checkout.
BILLING_DEMO_ENABLED = (
    DEBUG
    and not (STRIPE_SECRET_KEY or STRIPE_WEBHOOK_SECRET or STRIPE_PRICES or STRIPE_LIVE_MODE)
    and ("BILLING_DEMO_ENABLED" not in os.environ or environment.flag("BILLING_DEMO_ENABLED"))
)

ANALYTICS_ENABLED = environment.flag("ANALYTICS_ENABLED")
ADVERTISING_ENABLED = environment.flag("ADVERTISING_ENABLED")
PRIVACY_CONTACT_EMAIL = os.environ.get("PRIVACY_CONTACT_EMAIL", "").strip()
