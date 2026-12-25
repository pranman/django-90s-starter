"""Resend's transactional API, shared by account mail and the campaign worker."""
from uuid import uuid4

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.message import BadHeaderError


class DeliveryError(Exception):
    """Keep API responses, message contents and email addresses out of logs."""

    def __init__(self, reason, *, retryable=False):
        self.retryable = retryable
        super().__init__(reason)


def send_one(message, key):
    """Submit a single-recipient text or multipart message to Resend."""
    if settings.DEBUG or not settings.RESEND_API_KEY:
        raise DeliveryError("Resend is disabled")
    if len(message.to) != 1 or message.cc or message.bcc or message.attachments:
        raise DeliveryError("Expected one recipient and no attachments")
    message.message()  # Run Django's header-injection checks before using JSON.
    payload = {
        "from": message.from_email,
        "to": message.to,
        "subject": message.subject,
        "html" if message.content_subtype == "html" else "text": message.body,
    }
    for body, mimetype in getattr(message, "alternatives", []):
        if mimetype == "text/html":
            payload["html"] = body
    if message.reply_to:
        payload["reply_to"] = message.reply_to
    if message.extra_headers:
        payload["headers"] = message.extra_headers
    try:
        response = requests.post(
            "https://api.resend.com/emails",
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                "Idempotency-Key": key,
            },
            timeout=(3, 12),
            allow_redirects=False,
        )
        code = response.status_code
        if not 200 <= code < 300:
            raise DeliveryError(
                f"HTTP {code}", retryable=code >= 500 or code in {408, 409, 429}
            )
        identifier = response.json()["id"]
        if not isinstance(identifier, str) or not 0 < len(identifier) <= 120:
            raise ValueError
        return identifier
    except (requests.RequestException, KeyError, TypeError, ValueError):
        raise DeliveryError("Unconfirmed response", retryable=True) from None


class ResendBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                send_one(message, getattr(message, "delivery_key", str(uuid4())))
            except (BadHeaderError, DeliveryError):
                if not self.fail_silently:
                    raise
            else:
                sent += 1
        return sent
