"""Delete expired permission receipts and closed case references in small batches."""

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from privacy.models import ConsentReceipt, ErasureRequest


class Command(BaseCommand):
    help = "Preview privacy retention cleanup. Pass --apply to delete eligible records."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--closed-days", default=90, type=int)

    def handle(self, *args, **options):
        days = options["closed_days"]
        if days < 1:
            raise CommandError("--closed-days must be at least one day")
        now = timezone.now()
        receipts = ConsentReceipt.objects.filter(expires_at__lte=now)
        cases = ErasureRequest.objects.filter(
            closed_at__lt=now - timedelta(days=days),
            user__isnull=True,
            notification_failed=False,
        ).exclude(state=ErasureRequest.State.PENDING)
        for records in (receipts, cases):
            label = records.model._meta.label
            if not options["apply"]:
                self.stdout.write(f"Would delete {records.count()} {label} records")
                continue
            count = 0
            while batch := list(records.order_by("pk").values_list("pk", flat=True)[:500]):
                _, deleted = records.filter(pk__in=batch).delete()
                count += deleted.get(label, 0)
            self.stdout.write(f"Deleted {count} {label} records")
