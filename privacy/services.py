"""Purpose-specific opt-ins. Check again at dispatch, including off-request jobs."""

import json
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from uuid import UUID

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import ConsentReceipt, ErasureRequest

COOKIE = "privacy_choices"
MAX_AGE = 180 * 24 * 60 * 60
# Bump when the notice, purposes, recipient list or sharing materially change.
NOTICE_VERSION = "1"


def google_enabled():
    return settings.ADVERTISING_ENABLED and getattr(settings, "GOOGLE_ADS_ENABLED", False)


def meta_enabled():
    return settings.ADVERTISING_ENABLED and getattr(settings, "META_CAPI_ENABLED", False)


def advertising_enabled():
    return google_enabled() or meta_enabled()


def renewals_enabled():
    return advertising_enabled() and settings.TRACK_SUBSCRIPTION_RENEWALS


def revision():
    # Scope to the deployment and actual recipients, never credentials. Old queues
    # must fail the same check as old cookies after a destination or mode change.
    scope = {
        "site": settings.SITE_URL,
        "debug": settings.DEBUG,
        "live": settings.STRIPE_LIVE_MODE,
        "analytics": settings.ANALYTICS_ENABLED,
        "renewals": renewals_enabled(),
    }
    if google_enabled():
        scope["google"] = (
            getattr(settings, "GOOGLE_ADS_CUSTOMER_ID", ""),
            getattr(settings, "GOOGLE_ADS_SIGNUP_ACTION_ID", ""),
            getattr(settings, "GOOGLE_ADS_PURCHASE_ACTION_ID", ""),
        )
    if meta_enabled():
        scope["meta"] = getattr(settings, "META_PIXEL_ID", "")
    fingerprint = sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()[:24]
    return f"{NOTICE_VERSION}.{fingerprint}"


@dataclass(frozen=True)
class Consent:
    id: UUID | None = None
    analytics: bool = False
    advertising: bool = False
    decided: bool = False


def has_pending_erasure(user):
    return ErasureRequest.objects.filter(user=user, state=ErasureRequest.State.PENDING).exists()


def _receipt_id(request):
    value = request.get_signed_cookie(COOKIE, default="", max_age=MAX_AGE)
    if value == "reject":
        return "reject"
    try:
        return UUID(value)
    except ValueError:
        return None


def matches_receipt(request, consent_id):
    """Match the signed cookie to a receipt. Check can_track separately for permission."""
    return bool(isinstance(consent_id, UUID) and _receipt_id(request) == consent_id)


def _active():
    return ConsentReceipt.objects.filter(
        revision=revision(), expires_at__gt=timezone.now(), revoked_at__isnull=True,
    )


def current_consent(request):
    if hasattr(request, "_privacy_consent"):
        return request._privacy_consent
    token = _receipt_id(request)
    result = Consent(decided=token == "reject")
    if isinstance(token, UUID):
        user_id = getattr(getattr(request, "user", None), "pk", None)
        receipt = _active().filter(pk=token).first()
        if receipt and receipt.user_id == user_id:
            result = Consent(receipt.pk, receipt.analytics, receipt.advertising, True)
        elif receipt and user_id is None:
            # Awaiting email verification or logged out. Do not leak or reuse the grant.
            result = Consent(decided=True)
    request._privacy_consent = result
    return result


@transaction.atomic
def link_consent(request, user):
    """Bind an anonymous grant at signup/login. Never transfer it across accounts."""
    token = _receipt_id(request)
    if not isinstance(token, UUID) or not user.pk:
        return Consent(decided=token == "reject")
    # Use the same lock order as erasure and preference changes.
    if not get_user_model().objects.select_for_update().filter(pk=user.pk).exists():
        return Consent()
    if has_pending_erasure(user):
        return Consent()
    _active().filter(pk=token, user__isnull=True).update(user=user)
    receipt = _active().filter(pk=token, user=user).first()
    result = Consent()
    if receipt:
        result = Consent(receipt.pk, receipt.analytics, receipt.advertising, True)
    if getattr(getattr(request, "user", None), "pk", None) == user.pk:
        request._privacy_consent = result
    return result


def can_track(user_id, consent_id):
    """Check advertising permission at dispatch, even without a browser session."""
    if not advertising_enabled() or not user_id or not consent_id:
        return False
    try:
        return _active().filter(
            pk=consent_id, user_id=user_id, advertising=True,
            user__is_active=True, user__erasurerequest__isnull=True,
        ).exists()
    except (TypeError, ValueError, ValidationError):
        return False


def revoke(receipts):
    ids = list(receipts.select_for_update().filter(revoked_at__isnull=True)
               .order_by("pk").values_list("pk", flat=True))
    if ids:
        ConsentReceipt.objects.filter(pk__in=ids).update(revoked_at=timezone.now())
        if apps.is_installed("marketing"):
            from marketing.privacy import withdraw_consent

            withdraw_consent(ids)


@transaction.atomic
def set_choices(request, response, *, analytics=False, advertising=False):
    """Replace a grant. Replaying an old cookie cannot revive a withdrawn choice."""
    token = _receipt_id(request)
    user = None
    if request.user.is_authenticated:
        user = get_user_model().objects.select_for_update().filter(pk=request.user.pk).first()
        if user is None:
            # Account was deleted after authentication. Do not create an orphaned grant.
            analytics = advertising = False
    if user:
        # Withdrawal is account-wide. A new grant applies to this browser only.
        revoke(ConsentReceipt.objects.filter(user=user))
        if has_pending_erasure(user):
            analytics = advertising = False
    if isinstance(token, UUID):
        revoke(ConsentReceipt.objects.filter(pk=token))
    analytics = analytics and settings.ANALYTICS_ENABLED
    advertising = advertising and advertising_enabled()
    value = "reject"
    if analytics or advertising:
        grant = ConsentReceipt.objects.create(
            user=user, revision=revision(), analytics=analytics, advertising=advertising,
            expires_at=timezone.now() + timedelta(seconds=MAX_AGE),
        )
        value = str(grant.pk)
    response.set_signed_cookie(
        COOKIE, value, max_age=MAX_AGE, secure=settings.SESSION_COOKIE_SECURE,
        httponly=True, samesite="Lax",
    )
