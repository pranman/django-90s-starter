"""Bounded worker. Run periodically with a scheduler."""
from collections import Counter
from datetime import timedelta
from time import sleep

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from newsletter.campaigns import claim, dispatch
from newsletter.models import Delivery, Subscriber


class Command(BaseCommand):
    help = "Expire pending signups and process one batch of approved newsletter deliveries."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100, help="Maximum deliveries per run")

    def handle(self, *args, **options):
        if options["limit"] <= 0:
            raise CommandError("--limit must be positive")
        expired = Subscriber.objects.filter(
            status=Subscriber.Status.PENDING, requested_at__lt=timezone.now() - timedelta(days=2)
        )
        # A previously unsubscribed recipient may still have historic delivery rows.
        expired.update(email="", status=Subscriber.Status.OUT, stopped_reason="expired",
                       stopped_at=timezone.now())
        if not settings.NEWSLETTER_ENABLED:
            self.stdout.write("Newsletter sending is disabled.")
            return
        totals = Counter()
        for _ in range(options["limit"]):
            delivery = claim()
            if not delivery:
                break
            result = dispatch(delivery)
            if result:
                totals[result] += 1
            if result in (Delivery.Status.READY, Delivery.Status.FAILED, Delivery.Status.CHECK):
                # Stop the batch on a provider problem. Keep the remainder intact.
                break
            if result == Delivery.Status.ACCEPTED:
                sleep(0.6)
        self.stdout.write(f"Newsletter batch: {dict(totals)}")
        if totals[Delivery.Status.FAILED] or totals[Delivery.Status.CHECK]:
            raise CommandError("Inspect newsletter deliveries in the admin before continuing.")
