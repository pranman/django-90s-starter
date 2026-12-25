"""Newsletter consent is independent of accounts, payments and tracking."""
from datetime import timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Delivery, Subscriber


def fingerprint(value, purpose="email"):
    return salted_hmac(
        f"newsletter.{purpose}", value.strip().casefold(),
        secret=settings.NEWSLETTER_SIGNING_KEY, algorithm="sha256",
    ).hexdigest()


def signer(action):
    signer_type = signing.TimestampSigner if action == "confirm" else signing.Signer
    return signer_type(key=settings.NEWSLETTER_SIGNING_KEY, salt=f"newsletter.{action}")


def link(action, consent_id, origin):
    token = signer(action).sign(str(consent_id))
    return origin + reverse(f"newsletter:{action}", args=[token])


def read_token(action, token):
    kwargs = {"max_age": timedelta(hours=24)} if action == "confirm" else {}
    return UUID(signer(action).unsign(token, **kwargs))


@transaction.atomic
def prepare_subscription(email):
    subscriber, created = Subscriber.objects.select_for_update().get_or_create(
        fingerprint=fingerprint(email), defaults={"email": email}
    )
    if not created:
        if subscriber.status == Subscriber.Status.OUT:
            subscriber.status = Subscriber.Status.PENDING
            subscriber.consent_id = uuid4()
            subscriber.email = email
            subscriber.stopped_at = subscriber.confirmed_at = None
            subscriber.stopped_reason = ""
        elif subscriber.status != Subscriber.Status.PENDING:
            return None
        subscriber.requested_at = timezone.now()
        subscriber.save()
    return subscriber


def request_confirmation(email):
    subscriber = prepare_subscription(email)
    if not subscriber:
        return
    confirm = link("confirm", subscriber.consent_id, settings.SITE_URL)
    stop = link("unsubscribe", subscriber.consent_id, settings.SITE_URL)
    send_mail(
        f"Confirm your subscription to {settings.SITE_NAME}",
        f"Confirm that you want newsletter updates from {settings.SITE_NAME}.\n\n"
        f"Open this link and confirm within 24 hours:\n{confirm}\n\n"
        f"If you didn't request this, ignore this email or cancel the request:\n{stop}",
        settings.DEFAULT_FROM_EMAIL,
        [subscriber.email],
    )


def confirm_subscription(consent_id):
    return Subscriber.objects.filter(
        consent_id=consent_id, status=Subscriber.Status.PENDING
    ).update(status=Subscriber.Status.ACTIVE, confirmed_at=timezone.now())


def _stop(subscriber, status, reason):
    if subscriber.status == Subscriber.Status.ERASED:
        return
    if subscriber.status in {status, Subscriber.Status.BLOCKED} and status != Subscriber.Status.ERASED:
        return
    subscriber.email = ""
    subscriber.status = status
    subscriber.stopped_at = timezone.now()
    subscriber.stopped_reason = reason
    subscriber.save()
    Delivery.objects.filter(subscriber=subscriber, status=Delivery.Status.READY).update(
        status=Delivery.Status.SKIPPED, completed_at=subscriber.stopped_at
    )


@transaction.atomic
def unsubscribe(consent_id):
    subscriber = Subscriber.objects.select_for_update().filter(consent_id=consent_id).first()
    if subscriber:
        _stop(subscriber, Subscriber.Status.OUT, "unsubscribed")


@transaction.atomic
def suppress(email, reason):
    recipients = Subscriber.objects.select_for_update()
    key = fingerprint(email)
    if reason == "erasure":
        # Account deletion must not create a marketing record for a non-subscriber.
        subscriber = recipients.filter(fingerprint=key).first()
        if subscriber:
            _stop(subscriber, Subscriber.Status.ERASED, reason)
        return
    # Provider complaints and bounces also prevent future signup requests.
    subscriber, _ = recipients.get_or_create(fingerprint=key)
    _stop(subscriber, Subscriber.Status.BLOCKED, reason)
