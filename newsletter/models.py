"""One consent record per normalised address. No copy of the address in the queue."""
import uuid

from django.conf import settings
from django.core.validators import MaxLengthValidator, RegexValidator
from django.db import models
from django.utils import timezone


class Subscriber(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting confirmation"
        ACTIVE = "active", "Subscribed"
        OUT = "out", "Unsubscribed"
        BLOCKED = "blocked", "Suppressed"
        ERASED = "erased", "Erased"

    fingerprint = models.CharField(max_length=64, unique=True, editable=False)
    email = models.EmailField(blank=True)
    consent_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=12, choices=Status, default=Status.PENDING, db_index=True)
    requested_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    stopped_at = models.DateTimeField(null=True, blank=True)
    consent_version = models.CharField(max_length=32, default="newsletter-v1")
    stopped_reason = models.CharField(max_length=32, blank=True)

    def __str__(self):
        return self.email or f"Subscriber {self.pk} ({self.get_status_display()})"


class Campaign(models.Model):
    subject = models.CharField(
        max_length=160,
        validators=[RegexValidator(r"[\r\n]", "Use one line for the subject.", inverse_match=True)],
    )
    body = models.TextField(
        validators=[MaxLengthValidator(50_000)],
        help_text="Plain text. The sender address and unsubscribe link are added automatically.",
    )
    updated_at = models.DateTimeField(auto_now=True)
    queued_at = models.DateTimeField(null=True, editable=False)
    queued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, editable=False
    )
    # Freeze the message envelope so a retry cannot change what was approved.
    sender = models.CharField(max_length=320, editable=False)
    footer = models.CharField(max_length=500, editable=False)
    origin = models.URLField(editable=False)
    preview_only = models.BooleanField(default=True, editable=False)

    class Meta:
        permissions = [("send_campaign", "Can approve and queue newsletter campaigns")]

    def __str__(self):
        return self.subject


class Delivery(models.Model):
    class Status(models.TextChoices):
        READY = "ready", "Queued"
        SENDING = "sending", "In progress"
        ACCEPTED = "accepted", "Accepted by Resend"
        PREVIEW = "preview", "Local preview"
        SKIPPED = "skipped", "No longer subscribed"
        FAILED = "failed", "Rejected"
        CHECK = "check", "Check provider before retrying"

    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="deliveries")
    subscriber = models.ForeignKey(Subscriber, on_delete=models.PROTECT)
    consent_id = models.UUIDField(editable=False)
    status = models.CharField(max_length=12, choices=Status, default=Status.READY)
    attempts = models.PositiveSmallIntegerField(default=0)
    due_at = models.DateTimeField(default=timezone.now)
    first_attempt_at = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    provider_id = models.CharField(max_length=120, blank=True)
    last_error = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("campaign", "subscriber"), name="one_delivery_per_subscriber"
            )
        ]
        indexes = [models.Index(fields=("status", "due_at"))]

    def __str__(self):
        return f"{self.campaign_id} / {self.pk}"
