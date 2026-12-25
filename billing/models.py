import uuid

from django.conf import settings
from django.db import models


class BillingAccount(models.Model):
    """One customer per user per mode. Only Stripe reconciliation grants access."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    live = models.BooleanField()
    customer_id = models.CharField(max_length=255, null=True, unique=True)
    checkout_key = models.UUIDField(default=uuid.uuid4, editable=False)
    checkout_id = models.CharField(max_length=255, blank=True)
    checkout_lock_until = models.DateTimeField(null=True)

    subscription_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=40, blank=True)
    price_id = models.CharField(max_length=255, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    paid_until = models.DateTimeField(null=True)
    synced_at = models.DateTimeField(null=True)
    revision = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "live"], name="one_customer_per_mode")
        ]


class WebhookReceipt(models.Model):
    """Persist IDs for replay protection, never raw webhook payloads."""

    event_id = models.CharField(max_length=255, primary_key=True)
    processed_at = models.DateTimeField(auto_now_add=True, db_index=True)


class InvoicePaid(models.Model):
    """One settled invoice. Use the invoice ID as the downstream deduplication key."""

    invoice_id = models.CharField(max_length=255, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    subscription_id = models.CharField(max_length=255)
    live = models.BooleanField()
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    initial = models.BooleanField()
    paid_at = models.DateTimeField()
