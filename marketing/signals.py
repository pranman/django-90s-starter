"""Only queue after verified signup or payment. Never make outbound calls here."""

from datetime import timedelta

from allauth.account.models import EmailAddress
from allauth.account.signals import email_confirmed, user_signed_up
from django.conf import settings
from django.db import transaction
from django.dispatch import receiver
from django.utils import timezone

from billing.models import BillingAccount, InvoicePaid
from billing.signals import checkout_ready, invoice_paid
from privacy import services as consent
from privacy.models import ConsentReceipt

from .events import EVENT_AGE, enqueue
from .models import Attribution


def _browser(request):
    if not consent.meta_enabled():
        return ""
    value = request.headers.get("User-Agent", "")
    return value[:512] if value.isprintable() else ""


def _allowed(owner, grant_id):
    # Serialize with withdrawal and erasure before retaining any optional data.
    return (
        ConsentReceipt.objects.select_for_update().filter(pk=grant_id, user_id=owner).exists()
        and consent.can_track(owner, grant_id)
    )


@receiver(user_signed_up)
@transaction.atomic
def signup(sender, request, user, **kwargs):
    if not consent.advertising_enabled() or not user.pk:
        return
    grant = consent.link_consent(request, user)
    if grant.advertising and _allowed(user.pk, grant.id):
        Attribution.objects.update_or_create(
            consent_id=grant.id,
            defaults={"signup_at": timezone.now(), "signup_agent": _browser(request)},
        )


@receiver(email_confirmed)
@transaction.atomic
def verified(sender, request, email_address, **kwargs):
    if not consent.advertising_enabled() or not email_address.verified or not email_address.primary:
        return
    owner = email_address.user_id
    source = Attribution.objects.filter(
        consent__user_id=owner, signup_at__gt=timezone.now() - timedelta(days=1),
    ).first()
    if not source:
        return
    # Never borrow a grant from another browser, an email change or a duplicate
    # signup. Consume the marker even if this confirmation cannot be tracked.
    allowed = _allowed(owner, source.consent_id)
    Attribution.objects.filter(pk=source.pk).update(signup_at=None, signup_agent="")
    if (
        allowed and request is not None
        and getattr(request.user, "pk", None) in (None, owner)
        and consent.matches_receipt(request, source.consent_id)
        and not EmailAddress.objects.filter(user_id=owner).exclude(pk=email_address.pk).exists()
    ):
        enqueue(source, email_address.email)


@receiver(checkout_ready, sender=BillingAccount)
@transaction.atomic
def checkout(sender, request, account, **kwargs):
    if (
        not account.live or not consent.advertising_enabled()
        or request.user.pk != account.user_id
    ):
        return
    grant = consent.current_consent(request)
    record = grant.advertising and _allowed(account.user_id, grant.id)
    # When an open URL is reused, a previous browser's grant no longer applies.
    Attribution.objects.filter(checkout_key=account.checkout_key).update(
        checkout_at=None, checkout_key=None, checkout_agent="",
    )
    if record:
        Attribution.objects.update_or_create(
            consent_id=grant.id,
            defaults={
                "checkout_at": timezone.now(), "checkout_key": account.checkout_key,
                "checkout_agent": _browser(request),
            },
        )


@receiver(invoice_paid, sender=InvoicePaid)
def purchased(sender, invoice, checkout_key=None, **kwargs):
    # This signal already runs inside the billing receipt transaction.
    if (
        checkout_key is None or not consent.advertising_enabled()
        or not invoice.live or invoice.amount_minor <= 0
    ):
        return
    if not invoice.initial and not settings.TRACK_SUBSCRIPTION_RENEWALS:
        return
    if invoice.paid_at <= timezone.now() - EVENT_AGE:
        return
    key = BillingAccount.objects.filter(
        user_id=invoice.user_id, live=True, subscription_id=invoice.subscription_id,
    ).values_list("checkout_key", flat=True).first()
    if not key or key != checkout_key:
        return
    source = Attribution.objects.filter(
        checkout_key=key, consent__user_id=invoice.user_id, checkout_at__isnull=False,
    ).first()
    if not source or int(source.checkout_at.timestamp()) > int(invoice.paid_at.timestamp()):
        return
    if not _allowed(invoice.user_id, source.consent_id):
        return
    email = EmailAddress.objects.filter(
        user_id=invoice.user_id, verified=True, primary=True,
    ).values_list("email", flat=True).first()
    if email:
        enqueue(source, email, invoice=invoice)
    if invoice.initial:
        Attribution.objects.filter(pk=source.pk).update(
            checkout_agent="", checkout_key=key if settings.TRACK_SUBSCRIPTION_RENEWALS else None,
            checkout_at=source.checkout_at if settings.TRACK_SUBSCRIPTION_RENEWALS else None,
        )
