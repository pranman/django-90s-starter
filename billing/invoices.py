from datetime import UTC, datetime

from django.conf import settings

from .models import InvoicePaid
from .signals import invoice_paid


def record_payment(account, invoice):
    """Only settled, non-zero plan purchases and renewals count as conversions."""
    if (
        invoice.get("status") != "paid"
        or invoice.get("billing_reason") not in {"subscription_create", "subscription_cycle"}
        or invoice.get("amount_paid", 0) <= 0
        or invoice.get("amount_paid_off_stripe")
        or invoice.get("livemode") != account.live
        or invoice.get("customer") != account.customer_id
    ):
        return
    currency = invoice["currency"].upper()
    price = settings.STRIPE_PRICES.get(currency)
    details = (invoice.get("parent") or {}).get("subscription_details") or {}
    subscription = details.get("subscription")
    lines = invoice["lines"]
    if not price or not subscription or len(lines["data"]) != 1 or lines["has_more"]:
        return
    pricing = lines["data"][0].get("pricing") or {}
    if (pricing.get("price_details") or {}).get("price") != price:
        return
    payment, created = InvoicePaid.objects.get_or_create(
        invoice_id=invoice["id"],
        defaults={
            "user_id": account.user_id,
            "subscription_id": subscription,
            "live": account.live,
            "currency": currency,
            "amount_minor": invoice["amount_paid"],
            "initial": invoice["billing_reason"] == "subscription_create",
            "paid_at": datetime.fromtimestamp(invoice["status_transitions"]["paid_at"], UTC),
        },
    )
    if created:
        # An unrelated or older subscription may have the same customer and
        # price. Keep its paid receipt but never borrow a recent Checkout grant.
        metadata = details.get("metadata")
        matches = (
            isinstance(metadata, dict)
            and metadata.get("billing_checkout_ref") == account.checkout_key.hex
        )
        invoice_paid.send(
            sender=InvoicePaid, invoice=payment,
            checkout_key=account.checkout_key if matches else None,
        )
