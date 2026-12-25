import uuid

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import models
from django.utils import timezone


class ConsentReceipt(models.Model):
    """A short-lived record of a positive choice, without IP or user agent."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE)
    revision = models.CharField(max_length=80)
    analytics = models.BooleanField(default=False)
    advertising = models.BooleanField(default=False)
    granted_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True)


class AccountSession(models.Model):
    """Index authenticated database sessions for targeted account erasure."""

    session = models.OneToOneField(Session, on_delete=models.CASCADE, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)


class ErasureRequest(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", "Awaiting review"
        WITHDRAWN = "withdrawn", "Withdrawn by user"
        ERASED = "erased", "Account erased"
        PARTIAL = "partial", "Account erased with limited retention"
        DECLINED = "declined", "Request declined with explanation"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Only open cases can point at a user. Detach the identifier on closure.
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    state = models.CharField(max_length=12, choices=State, default=State.PENDING)
    requested_at = models.DateTimeField(default=timezone.now, db_index=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    notification_failed = models.BooleanField(default=False)

    class Meta:
        permissions = [("review_erasure", "Can resolve erasure requests and erase accounts")]
        ordering = ["requested_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(state="pending", user__isnull=False, closed_at__isnull=True)
                    | (~models.Q(state="pending") & models.Q(user__isnull=True, closed_at__isnull=False))
                ),
                name="erasure_open_or_anonymous",
            )
        ]

    def __str__(self):
        return f"Erasure {self.id}"
