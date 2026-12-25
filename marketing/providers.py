"""Fixed provider endpoints. Never expose API errors, tokens or payloads in logs."""

import json
from time import monotonic

import requests
from django.conf import settings

from .models import Conversion


class DeliveryError(Exception):
    def __init__(self, status=None, retryable=True):
        self.status = status
        self.retryable = retryable


def _post(session, url, **kwargs):
    try:
        response = session.post(url, timeout=(3, 8), allow_redirects=False, **kwargs)
        code = response.status_code
        if not 200 <= code < 300:
            raise DeliveryError(code, retryable=code >= 500 or code in {408, 429})
        body = response.json()
        if not isinstance(body, dict):
            raise DeliveryError(code)
        return body
    except (requests.RequestException, ValueError):
        raise DeliveryError() from None


class Providers:
    """Reuse the TLS connection pool and OAuth token within one worker batch."""

    def __init__(self, session):
        self.session = session
        self.token = None
        self.expires_at = 0

    def _oauth(self):
        if self.token and self.expires_at > monotonic():
            return self.token
        response = _post(self.session, "https://oauth2.googleapis.com/token", data={
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
            "refresh_token": settings.GOOGLE_OAUTH_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        })
        if not response.get("access_token"):
            raise DeliveryError()
        self.token = response["access_token"]
        self.expires_at = monotonic() + max(0, response.get("expires_in", 0) - 60)
        return self.token

    def send(self, item, allowed):
        if item.provider == Conversion.Provider.GOOGLE:
            target = {
                "operatingAccount": {"accountType": "GOOGLE_ADS", "accountId": settings.GOOGLE_ADS_CUSTOMER_ID},
                "productDestinationId": (
                    settings.GOOGLE_ADS_SIGNUP_ACTION_ID if item.kind == Conversion.Kind.SIGNUP
                    else settings.GOOGLE_ADS_PURCHASE_ACTION_ID
                ),
            }
            if settings.GOOGLE_ADS_LOGIN_CUSTOMER_ID:
                target["loginAccount"] = {
                    "accountType": "GOOGLE_ADS", "accountId": settings.GOOGLE_ADS_LOGIN_CUSTOMER_ID,
                }
            token = self._oauth()
            if not allowed():
                return None
            result = _post(
                self.session, "https://datamanager.googleapis.com/v1/events:ingest",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "destinations": [target], "encoding": "HEX",
                    "events": [{**item.payload, "transactionId": item.pk}],
                },
            )
            if not result.get("requestId"):
                raise DeliveryError()
            return result["requestId"]
        if item.provider == Conversion.Provider.META:
            if not allowed():
                return None
            result = _post(
                self.session,
                f"https://graph.facebook.com/v27.0/{settings.META_PIXEL_ID}/events",
                data={
                    "access_token": settings.META_CAPI_ACCESS_TOKEN,
                    "data": json.dumps([{**item.payload, "event_id": item.pk}]),
                },
            )
            if result.get("events_received") != 1:
                raise DeliveryError()
            return result.get("fbtrace_id", "")
        raise DeliveryError(retryable=False)
