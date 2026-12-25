"""Construct service events without sending raw contact details or page URLs."""

from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from privacy.services import google_enabled, meta_enabled

from .models import Conversion

Kind = Conversion.Kind
Provider = Conversion.Provider
CLICK_AGE = timedelta(days=30)
EVENT_AGE = timedelta(days=7)


def _digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def _value(amount, currency):
    # Stripe API minor units, including legacy two-decimal ISK and UGX charges.
    if currency in {"BIF", "CLP", "DJF", "GNF", "JPY", "KMF", "KRW", "MGA",
                    "PYG", "RWF", "VND", "VUV", "XAF", "XOF", "XPF"}:
        return amount
    if currency in {"BHD", "JOD", "KWD", "OMR", "TND"}:
        return amount / 1000
    return amount / 100


def _google_email(address):
    local, _, domain = address.rpartition("@")
    if domain in {"gmail.com", "googlemail.com"}:
        local = local.split("+", 1)[0].replace(".", "")
    return _digest(f"{local}@{domain}").upper()


def enqueue(source, email, *, invoice=None):
    """Create one delivery per eligible network, at most once per business event."""
    email = email.strip().lower()
    when = invoice.paid_at if invoice else timezone.now()
    if invoice:
        kind = Kind.PURCHASE if invoice.initial else Kind.RENEWAL
        identity = f"invoice/{invoice.invoice_id}"
        amount = _value(invoice.amount_minor, invoice.currency)
    else:
        kind = Kind.SIGNUP
        identity = f"signup/{source.consent_id}"

    def store(provider, body):
        event_id = _digest(f"{provider}/{identity}")
        Conversion.objects.get_or_create(
            id=event_id, defaults={
                "consent_id": source.consent_id, "kind": kind, "provider": provider,
                "occurred_at": when, "payload": body,
            },
        )

    if google_enabled():
        event = {
            "eventSource": "OTHER" if kind == Kind.RENEWAL else "WEB",
            "eventTimestamp": when.isoformat(),
            "consent": {"adUserData": "CONSENT_GRANTED", "adPersonalization": "CONSENT_DENIED"},
            "userData": {"userIdentifiers": [{"emailAddress": _google_email(email)}]},
        }
        if (
            kind != Kind.RENEWAL and source.click_id and source.clicked_at
            # Leave room for delivery retries within the click retention period.
            and when - (CLICK_AGE - EVENT_AGE) < source.clicked_at <= when
        ):
            event["adIdentifiers"] = {source.click_type: source.click_id}
        if invoice:
            event.update(conversionValue=amount, currency=invoice.currency)
        store(Provider.GOOGLE, event)

    if meta_enabled():
        event = {
            "event_name": "CompleteRegistration" if kind == Kind.SIGNUP else "Purchase",
            "event_time": int(when.timestamp()),
            "user_data": {"em": [_digest(email)]},
            "action_source": "system_generated" if kind == Kind.RENEWAL else "website",
        }
        if kind != Kind.RENEWAL:
            agent = source.signup_agent if kind == Kind.SIGNUP else source.checkout_agent
            if not agent:
                return  # Meta website events require a browser user agent.
            event["user_data"]["client_user_agent"] = agent
            route = "accounts:signup" if kind == Kind.SIGNUP else "billing:plans"
            event["event_source_url"] = settings.SITE_URL + reverse(route)
        if invoice:
            event["custom_data"] = {"value": amount, "currency": invoice.currency}
        store(Provider.META, event)
