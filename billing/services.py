"""Stripe v1 snapshot integration. Network I/O stays outside database locks."""

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import stripe
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from .invoices import record_payment
from .models import BillingAccount, WebhookReceipt
from .signals import checkout_ready


class BillingUnavailable(Exception):
    """Retry rather than assume the state of a remote operation."""


class AlreadySubscribed(Exception):
    """A subscription needs managing rather than a new Checkout."""


class PendingErasure(Exception):
    """No new billing activity while an account is being removed."""


def stripe_api():
    return stripe.StripeClient(
        settings.STRIPE_SECRET_KEY,
        http_client=stripe.RequestsClient(timeout=(2, 5)),
        max_network_retries=0,
    ).v1


def _snapshot(api, account):
    # Use Stripe's *current* state even for old or reordered webhook deliveries.
    # A dedicated customer must have at most one non-terminal subscription.
    page = api.subscriptions.list({
        "customer": account.customer_id, "limit": 10, "expand": ["data.latest_invoice"],
    }).to_dict()
    active = [
        sub for sub in page["data"]
        if sub["status"] not in {"canceled", "incomplete_expired"}
    ]
    state = {"status": "", "price_id": "", "currency": "", "subscription_id": "", "paid_until": None}
    if page["has_more"] or len(active) > 1:
        return {**state, "status": "review"}
    if not active:
        return state
    sub = active[0]
    if sub["customer"] != account.customer_id or sub["livemode"] != account.live:
        raise BillingUnavailable
    state.update(status=sub["status"], subscription_id=sub["id"], currency=sub["currency"].upper())
    items = sub["items"]["data"]
    if len(items) != 1 or sub["items"].get("has_more"):
        return {**state, "status": "review"}
    item = items[0]
    state["price_id"] = item["price"]["id"]
    invoice = sub.get("latest_invoice")
    if (
        sub["status"] == "active"
        and state["price_id"] == settings.STRIPE_PRICES.get(state["currency"])
        and not sub.get("pause_collection")
        and isinstance(invoice, dict)
        and invoice.get("status") == "paid"
    ):
        end = item["current_period_end"]
        if sub.get("cancel_at"):
            end = min(sub["cancel_at"], end)
        state["paid_until"] = datetime.fromtimestamp(end, UTC)
    return state


def sync_account(account, *, api=None, event_id=None, invoice=None):
    """Commit access and optional receipt together, with optimistic concurrency."""
    current = BillingAccount.objects.filter(
        pk=account.pk, customer_id=account.customer_id, revision=account.revision,
    )
    try:
        state = _snapshot(api or stripe_api(), account)
    except (BillingUnavailable, stripe.StripeError):
        # A failed webhook could mean a cancellation. Deny pending a retry.
        if event_id:
            current.update(paid_until=None, revision=F("revision") + 1)
        raise
    with transaction.atomic():
        if event_id:
            _, created = WebhookReceipt.objects.get_or_create(event_id=event_id)
            if not created:
                return
        if not current.update(**state, synced_at=timezone.now(), revision=F("revision") + 1):
            # Another refresh won. Never overwrite it with an older snapshot.
            raise BillingUnavailable
        if invoice is not None:
            record_payment(account, invoice)
    if not event_id:
        account.refresh_from_db()


def process_event(event):
    kind = event["type"]
    if kind not in {
        "customer.deleted", "customer.subscription.created", "customer.subscription.updated",
        "customer.subscription.paused", "customer.subscription.resumed",
        "customer.subscription.deleted", "invoice.paid", "invoice.payment_failed",
        "checkout.session.completed", "invoice.payment_succeeded",
    }:
        return
    event_id = event["id"]
    obj = event["data"]["object"]
    customer = obj["id"] if kind == "customer.deleted" else obj.get("customer")
    if not customer or WebhookReceipt.objects.filter(pk=event_id).exists():
        return
    # Ignore unrelated customers, never attach based on email or event metadata.
    account = BillingAccount.objects.filter(customer_id=customer, live=event["livemode"]).first()
    if not account:
        return
    if kind == "customer.deleted":
        with transaction.atomic():
            WebhookReceipt.objects.get_or_create(event_id=event_id)
            BillingAccount.objects.filter(pk=account.pk).delete()
    else:
        invoice = obj if kind == "invoice.payment_succeeded" else None
        sync_account(account, event_id=event_id, invoice=invoice)


def _hosted_url(url, host):
    if not url or urlsplit(url).scheme != "https" or urlsplit(url).netloc != host:
        raise BillingUnavailable
    return url


def _ensure_customer(api, account, user):
    if not account.customer_id:
        customer = api.customers.create(
            {"email": user.email}, options={"idempotency_key": f"customer:{account.pk}"},
        )
        if customer.livemode != account.live or not customer.id:
            raise BillingUnavailable
        BillingAccount.objects.filter(pk=account.pk, customer_id__isnull=True).update(
            customer_id=customer.id,
        )
        account.refresh_from_db()
        if account.customer_id != customer.id:
            raise BillingUnavailable


def checkout_url(user, currency, *, request=None):
    """Serialize attempts without holding a database transaction during Stripe I/O."""
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=user.pk)
        if apps.is_installed("privacy"):
            from privacy.services import has_pending_erasure

            if has_pending_erasure(user):
                raise PendingErasure
        now = timezone.now()
        account, _ = BillingAccount.objects.get_or_create(user=user, live=settings.STRIPE_LIVE_MODE)
        if account.checkout_lock_until and account.checkout_lock_until > now:
            raise BillingUnavailable
        lease = now + timedelta(minutes=2)
        account.checkout_lock_until = lease
        account.save(update_fields=["checkout_lock_until"])
    try:
        url = _checkout(account, user, currency)
        if request is not None:
            checkout_ready.send(sender=BillingAccount, request=request, account=account)
        return url
    finally:
        BillingAccount.objects.filter(pk=account.pk, checkout_lock_until=lease).update(
            checkout_lock_until=None,
        )


def _checkout(account, user, currency):
    price_id = settings.STRIPE_PRICES[currency]
    api = stripe_api()
    _ensure_customer(api, account, user)
    # Check even if a webhook has not arrived yet. A past-due or incomplete
    # subscription must be repaired or cancelled before another can start.
    sync_account(account, api=api)
    if account.status:
        raise AlreadySubscribed

    if account.checkout_id:
        session = api.checkout.sessions.retrieve(
            account.checkout_id, {"expand": ["subscription", "line_items"]},
        ).to_dict()
        if session["customer"] != account.customer_id or session["livemode"] != account.live:
            raise BillingUnavailable
        if session["status"] == "open":
            if (
                session["line_items"]["data"][0]["price"]["id"] == price_id
                and session["currency"] == currency.lower()
            ):
                return _hosted_url(session["url"], "checkout.stripe.com")
            # The price or currency changed. Expire the old URL before issuing
            # another. If the user completed payment meanwhile, Stripe refuses.
            expired = api.checkout.sessions.expire(account.checkout_id)
            if expired.status != "expired":
                raise BillingUnavailable
        elif session["status"] != "expired" and (
            session["status"] != "complete"
            or (session.get("subscription") or {}).get("status") not in {"canceled", "incomplete_expired"}
        ):
            raise AlreadySubscribed
        # Rotate exactly once after the old session can no longer be used.
        key = uuid.uuid4()
        if not BillingAccount.objects.filter(pk=account.pk, checkout_key=account.checkout_key).update(
            checkout_key=key, checkout_id="",
        ):
            raise BillingUnavailable
        account.checkout_key = key

    session = api.checkout.sessions.create(
        {
            "mode": "subscription",
            "customer": account.customer_id,
            "line_items": [{"price": price_id, "quantity": 1}],
            "currency": currency.lower(),
            "adaptive_pricing": {"enabled": False},
            "billing_address_collection": "required",
            "success_url": settings.SITE_URL + reverse("billing:success"),
            "cancel_url": settings.SITE_URL + reverse("billing:plans"),
        },
        options={"idempotency_key": f"checkout:{account.checkout_key}"},
    )
    if (
        session.customer != account.customer_id or session.livemode != account.live
        or session.currency != currency.lower()
    ):
        raise BillingUnavailable
    if not BillingAccount.objects.filter(pk=account.pk, checkout_key=account.checkout_key).update(
        checkout_id=session.id,
    ):
        raise BillingUnavailable
    return _hosted_url(session.url, "checkout.stripe.com")


def portal_url(account):
    session = stripe_api().billing_portal.sessions.create({
        "customer": account.customer_id,
        "return_url": settings.SITE_URL + reverse("billing:plans"),
    })
    return _hosted_url(session.url, "billing.stripe.com")
