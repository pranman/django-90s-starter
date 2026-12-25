"""Review a fixed audience and queue one independently retryable message per recipient."""
import json
from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.mail import EmailMessage
from django.core.mail.message import BadHeaderError
from django.db import transaction
from django.utils import timezone

from .consent import link
from .mail import DeliveryError, send_one
from .models import Campaign, Delivery, Subscriber

LOCAL_BACKENDS = {
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.filebased.EmailBackend",
    "django.core.mail.backends.locmem.EmailBackend",
}


class ReviewError(Exception):
    pass


def _preview():
    return settings.DEBUG or settings.EMAIL_BACKEND != "newsletter.mail.ResendBackend"


def _audience():
    return list(Subscriber.objects.filter(
        status=Subscriber.Status.ACTIVE, confirmed_at__isnull=False,
    ).exclude(email="").order_by("pk").values_list("pk", "consent_id"))


def _envelope():
    return {
        "sender": settings.DEFAULT_FROM_EMAIL,
        "footer": settings.NEWSLETTER_SENDER_ADDRESS or "Local preview",
        "origin": settings.SITE_URL,
        "preview_only": _preview(),
    }


def _digest(campaign, audience, envelope, user):
    review = [user.pk, campaign.pk, campaign.subject, campaign.body, audience, envelope]
    return sha256(json.dumps(review, default=str, sort_keys=True).encode()).hexdigest()


def _signer():
    return signing.TimestampSigner(salt="newsletter.review")


def review(campaign, user):
    audience = _audience()
    envelope = _envelope()
    return {
        **envelope,
        "count": len(audience),
        "review_token": _signer().sign(_digest(campaign, audience, envelope, user)),
    }


@transaction.atomic
def approve(campaign_id, user, token):
    if not user.is_staff or not user.has_perms(["newsletter.change_campaign", "newsletter.send_campaign"]):
        raise PermissionDenied
    campaign = Campaign.objects.select_for_update().get(pk=campaign_id)
    if campaign.queued_at or not settings.NEWSLETTER_ENABLED:
        raise ReviewError("This campaign cannot be queued.")
    audience = _audience()
    if not audience:
        raise ReviewError("There are no confirmed subscribers.")
    envelope = _envelope()
    try:
        digest = _signer().unsign(token, max_age=900)
    except signing.BadSignature:
        raise ReviewError("Review expired. Check the message again.") from None
    if digest != _digest(campaign, audience, envelope, user):
        raise ReviewError("The draft or audience changed. Check the new version before approving.")

    for name, value in envelope.items():
        setattr(campaign, name, value)
    campaign.queued_by = user
    campaign.queued_at = timezone.now()
    campaign.full_clean()
    campaign.save()
    Delivery.objects.bulk_create([
        Delivery(campaign=campaign, subscriber_id=pk, consent_id=identifier)
        for pk, identifier in audience
    ], batch_size=500)
    return len(audience)


@transaction.atomic
def claim():
    """Record the first attempt before I/O. A dead worker releases its lease in 5 minutes."""
    now = timezone.now()
    delivery = (
        Delivery.objects.select_for_update(skip_locked=True)
        .filter(status__in=[Delivery.Status.READY, Delivery.Status.SENDING], due_at__lte=now)
        .order_by("due_at", "id").first()
    )
    if delivery is None:
        return None
    delivery.first_attempt_at = delivery.first_attempt_at or now
    delivery.due_at = now + timedelta(minutes=5)
    delivery.attempts += 1
    delivery.status = Delivery.Status.SENDING
    delivery.save(update_fields=["first_attempt_at", "due_at", "attempts", "status"])
    return delivery


def _message(campaign, subscriber):
    stop = link("unsubscribe", subscriber.consent_id, campaign.origin)
    return EmailMessage(
        subject=campaign.subject,
        body=f"{campaign.body}\n\n--\n{campaign.footer}\nUnsubscribe: {stop}",
        from_email=campaign.sender,
        to=[subscriber.email],
        headers={
            "List-Unsubscribe": f"<{stop}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )


@transaction.atomic
def dispatch(claimed):
    # Lock in the same order as opt-out and erasure. Consent cannot be withdrawn
    # between the final check and the bounded provider request.
    subscriber = Subscriber.objects.select_for_update().get(pk=claimed.subscriber_id)
    row = Delivery.objects.select_for_update().get(pk=claimed.pk)
    if row.status != Delivery.Status.SENDING or row.attempts != claimed.attempts:
        return None
    campaign = row.campaign
    now = timezone.now()
    row.last_error = ""
    if (
        subscriber.status != Subscriber.Status.ACTIVE
        or subscriber.consent_id != row.consent_id
        or not subscriber.confirmed_at or not subscriber.email
    ):
        row.status = Delivery.Status.SKIPPED
    elif (
        not settings.NEWSLETTER_ENABLED or _preview() != campaign.preview_only
        or (campaign.preview_only and settings.EMAIL_BACKEND not in LOCAL_BACKENDS)
    ):
        row.status, row.last_error = Delivery.Status.CHECK, "Mail mode changed"
    elif now - row.first_attempt_at >= timedelta(hours=23):
        # Resend's idempotency keys expire after 24 hours. Never blindly resend.
        row.status, row.last_error = Delivery.Status.CHECK, "Reconciliation required"
    else:
        try:
            message = _message(campaign, subscriber)
            if campaign.preview_only:
                message.send()
                row.status = Delivery.Status.PREVIEW
            else:
                row.provider_id = send_one(message, f"campaign/{row.pk}")
                row.status = Delivery.Status.ACCEPTED
        except DeliveryError as exc:
            row.last_error = str(exc)
            if exc.retryable and row.attempts < 7:
                row.status = Delivery.Status.READY
                row.due_at = now + timedelta(minutes=2 ** (row.attempts - 1))
            else:
                row.status = Delivery.Status.CHECK if exc.retryable else Delivery.Status.FAILED
        except (BadHeaderError, OSError):
            row.status, row.last_error = Delivery.Status.FAILED, "Invalid message or preview error"
    if row.status != Delivery.Status.READY:
        row.completed_at = timezone.now()
    row.save()
    return row.status
