from django.db import models
from django.utils import timezone


class Attribution(models.Model):
    """Optional short-lived context linked to an explicit advertising grant."""

    consent = models.OneToOneField("privacy.ConsentReceipt", primary_key=True, on_delete=models.CASCADE)
    click_type = models.CharField(max_length=8, blank=True)
    click_id = models.CharField(max_length=256, blank=True)
    clicked_at = models.DateTimeField(null=True)
    signup_at = models.DateTimeField(null=True)
    signup_agent = models.CharField(max_length=512, blank=True)
    checkout_key = models.UUIDField(null=True, unique=True)
    checkout_at = models.DateTimeField(null=True)
    checkout_agent = models.CharField(max_length=512, blank=True)


class Conversion(models.Model):
    class Provider(models.TextChoices):
        GOOGLE = "google", "Google Ads"
        META = "meta", "Meta Conversions API"

    class Kind(models.TextChoices):
        SIGNUP = "signup", "Verified signup"
        PURCHASE = "purchase", "Subscription purchase"
        RENEWAL = "renewal", "Automatic renewal"

    class State(models.TextChoices):
        READY = "ready", "Queued"
        SENT = "sent", "API accepted"
        FAILED = "failed", "Review needed"

    id = models.CharField(max_length=64, primary_key=True)
    provider = models.CharField(max_length=8, choices=Provider)
    kind = models.CharField(max_length=10, choices=Kind)
    consent = models.ForeignKey("privacy.ConsentReceipt", on_delete=models.CASCADE)
    occurred_at = models.DateTimeField(db_index=True)
    payload = models.JSONField()
    state = models.CharField(max_length=10, choices=State, default=State.READY)
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    # Provider request reference for diagnostics, never a raw response body.
    reference = models.CharField(max_length=255, blank=True)
    last_status = models.PositiveSmallIntegerField(null=True)

    class Meta:
        indexes = [models.Index(fields=["state", "available_at"])]
