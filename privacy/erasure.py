"""The review boundary. No external calls while holding database locks."""

import logging
from functools import partial

from allauth.account.models import EmailAddress
from django.apps import apps
from django.conf import settings
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import AccountSession, ConsentReceipt, ErasureRequest
from .services import revoke

logger = logging.getLogger(__name__)
State = ErasureRequest.State


class ReviewBlocked(Exception):
    """No local erasure was committed. A reviewer needs to resolve a hold."""


def _notify(case_id, address, state):
    notices = {
        State.PENDING: "We received your data deletion request. Your subscription is not cancelled automatically.",
        State.WITHDRAWN: "You withdrew your data deletion request.",
        State.ERASED: "We deleted your account and its associated application data.",
        State.PARTIAL: "We deleted your account. The limited retention explained separately still applies.",
        State.DECLINED: "We closed your request without deleting your account. See the separate explanation of your rights.",
    }
    subject = f"[{settings.SITE_NAME}] Data deletion request"
    text = f"{notices[state]}\n\nReference {case_id}"
    if settings.PRIVACY_CONTACT_EMAIL:
        text += f"\nContact {settings.PRIVACY_CONTACT_EMAIL} with any questions."
    try:
        if send_mail(subject, text, None, [address]) != 1:
            raise RuntimeError
        if state == State.PENDING and settings.PRIVACY_CONTACT_EMAIL:
            count = send_mail(
                subject, f"Review request {case_id} in the privacy admin.",
                None, [settings.PRIVACY_CONTACT_EMAIL],
            )
            if count != 1:
                raise RuntimeError
    except Exception:
        # Mail errors may include recipient addresses or service credentials.
        ErasureRequest.objects.filter(pk=case_id).update(notification_failed=True)
        logger.error("Manual notification follow-up needed for deletion request %s", case_id)


@transaction.atomic
def open_request(user):
    owner = get_user_model().objects.select_for_update().get(pk=user.pk)
    case, created = ErasureRequest.objects.get_or_create(user=owner)
    if created:
        revoke(ConsentReceipt.objects.filter(user=owner))
        transaction.on_commit(partial(_notify, case.pk, owner.email, case.state))
    return case


def _close(case, state, address):
    case.state = state
    case.user = None
    case.closed_at = timezone.now()
    case.save(update_fields=["state", "user", "closed_at"])
    transaction.on_commit(partial(_notify, case.pk, address, state))


@transaction.atomic
def withdraw_request(user):
    owner = get_user_model().objects.select_for_update().get(pk=user.pk)
    case = ErasureRequest.objects.select_for_update().filter(user=owner).first()
    if not case:
        return False
    _close(case, State.WITHDRAWN, owner.email)
    return True


def _redact_admin_history(model, ids):
    # Retain the operator and action without an identifying object label.
    LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(model), object_id__in=list(map(str, ids)),
    ).update(object_id=None, object_repr="Erased account", change_message="")


@transaction.atomic
def resolve(case_id, reviewer, outcome):
    """Called after operator review. A stale or already-closed case is a no-op."""
    if not (reviewer.is_active and reviewer.is_staff and reviewer.has_perm("privacy.review_erasure")):
        raise PermissionDenied
    if outcome not in (State.ERASED, State.PARTIAL, State.DECLINED):
        raise ValueError("Unknown erasure outcome")
    owner_id = ErasureRequest.objects.filter(pk=case_id).values_list("user_id", flat=True).first()
    if not owner_id:
        return False
    if owner_id == reviewer.pk:
        raise PermissionDenied

    User = get_user_model()
    owner = User.objects.select_for_update().filter(pk=owner_id).first()
    case = ErasureRequest.objects.select_for_update().get(pk=case_id)
    if owner is None or case.user_id != owner.pk:
        return False
    if outcome == State.DECLINED:
        _close(case, outcome, owner.email)
        return True

    if owner.is_staff or owner.is_superuser:
        raise ReviewBlocked("Transfer responsibilities and remove staff access before erasure.")

    from billing.privacy import prepare_erasure

    if not prepare_erasure(owner):
        raise ReviewBlocked("Resolve the active Stripe or Checkout state and sync billing first.")
    if apps.is_installed("newsletter"):
        from newsletter.privacy import erase_for_user

        erase_for_user(owner)
    if apps.is_installed("marketing"):
        from marketing.privacy import erase_for_user

        erase_for_user(owner)

    _redact_admin_history(User, [owner.pk])
    _redact_admin_history(EmailAddress, EmailAddress.objects.filter(user=owner).values_list("pk", flat=True))
    sessions = AccountSession.objects.filter(user=owner).values("session_id")
    Session.objects.filter(pk__in=sessions).delete()
    _close(case, outcome, owner.email)
    # Related app records, verified addresses and consent receipts cascade.
    owner.delete()
    return True
