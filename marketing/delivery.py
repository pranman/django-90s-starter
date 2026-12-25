from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from privacy.services import can_track, google_enabled, meta_enabled

from .events import CLICK_AGE, EVENT_AGE
from .models import Attribution, Conversion
from .providers import DeliveryError

MAX_ATTEMPTS = 9


def prune():
    now = timezone.now()
    invalid = Q(consent__revoked_at__isnull=False) | Q(consent__expires_at__lte=now)
    Conversion.objects.filter(invalid | Q(occurred_at__lte=now - EVENT_AGE)).delete()
    Attribution.objects.filter(invalid).delete()
    Attribution.objects.filter(clicked_at__lte=now - CLICK_AGE).update(
        click_type="", click_id="", clicked_at=None,
    )
    Attribution.objects.filter(signup_at__lte=now - timedelta(days=1)).update(
        signup_at=None, signup_agent="",
    )
    Attribution.objects.filter(checkout_at__lte=now - EVENT_AGE).update(checkout_agent="")


def ready():
    return Conversion.objects.filter(
        state=Conversion.State.READY, available_at__lte=timezone.now(),
    ).order_by("available_at")


def deliver(item, providers):
    """Claim one row atomically. A crashed worker leaves a two-minute lease."""
    now = timezone.now()
    lease = now + timedelta(minutes=2)
    if not ready().filter(pk=item.pk, attempts=item.attempts).update(
        available_at=lease, attempts=item.attempts + 1,
    ):
        return "skipped"
    claimed = Conversion.objects.filter(pk=item.pk, available_at=lease)

    def allowed():
        return (
            not settings.DEBUG
            and item.occurred_at > timezone.now() - EVENT_AGE
            and (item.kind != Conversion.Kind.RENEWAL or settings.TRACK_SUBSCRIPTION_RENEWALS)
            and (google_enabled() if item.provider == Conversion.Provider.GOOGLE else meta_enabled())
            and claimed.exists()
            and can_track(item.consent.user_id, item.consent_id)
        )

    try:
        reference = providers.send(item, allowed) if allowed() else None
    except DeliveryError as error:
        if not error.retryable or item.attempts + 1 >= MAX_ATTEMPTS:
            claimed.update(state=Conversion.State.FAILED, last_status=error.status, payload={})
            return "failed"
        claimed.update(
            available_at=now + timedelta(minutes=min(2 ** item.attempts, 60)),
            last_status=error.status,
        )
        return "retry"
    if reference is None:
        claimed.delete()
        return "discarded"
    claimed.update(state=Conversion.State.SENT, reference=reference[:255], payload={}, last_status=None)
    return "accepted"
