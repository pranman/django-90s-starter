"""Optional server-side measurement settings, loaded after the environment."""

import os
import re

from django.core.exceptions import ImproperlyConfigured

from config.environment import flag, required


def _identifier(name, pattern):
    value = required(name)
    if not re.fullmatch(pattern, value):
        raise ImproperlyConfigured(f"Invalid {name}. Use digits without spaces or hyphens.")
    return value


GOOGLE_ADS_ENABLED = flag("GOOGLE_ADS_ENABLED")
META_CAPI_ENABLED = flag("META_CAPI_ENABLED")
TRACK_SUBSCRIPTION_RENEWALS = flag("TRACK_SUBSCRIPTION_RENEWALS")
if flag("ADVERTISING_ENABLED") and GOOGLE_ADS_ENABLED:
    GOOGLE_ADS_CUSTOMER_ID = _identifier("GOOGLE_ADS_CUSTOMER_ID", r"[0-9]{10}")
    GOOGLE_ADS_LOGIN_CUSTOMER_ID = ""
    if os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID", "").strip():
        GOOGLE_ADS_LOGIN_CUSTOMER_ID = _identifier("GOOGLE_ADS_LOGIN_CUSTOMER_ID", r"[0-9]{10}")
    GOOGLE_ADS_SIGNUP_ACTION_ID = _identifier("GOOGLE_ADS_SIGNUP_ACTION_ID", r"[0-9]+")
    GOOGLE_ADS_PURCHASE_ACTION_ID = _identifier("GOOGLE_ADS_PURCHASE_ACTION_ID", r"[0-9]+")
    if GOOGLE_ADS_SIGNUP_ACTION_ID == GOOGLE_ADS_PURCHASE_ACTION_ID:
        raise ImproperlyConfigured("Choose different signup and purchase conversion actions.")
    GOOGLE_OAUTH_CLIENT_ID = required("GOOGLE_OAUTH_CLIENT_ID")
    GOOGLE_OAUTH_CLIENT_SECRET = required("GOOGLE_OAUTH_CLIENT_SECRET")
    GOOGLE_OAUTH_REFRESH_TOKEN = required("GOOGLE_OAUTH_REFRESH_TOKEN")
if flag("ADVERTISING_ENABLED") and META_CAPI_ENABLED:
    META_PIXEL_ID = _identifier("META_PIXEL_ID", r"[0-9]+")
    META_CAPI_ACCESS_TOKEN = required("META_CAPI_ACCESS_TOKEN")
