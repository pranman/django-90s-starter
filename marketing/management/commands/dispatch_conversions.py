from collections import Counter

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from marketing.delivery import deliver, prune, ready
from marketing.providers import Providers


class Command(BaseCommand):
    help = "Report queued conversions. Use --send for delivery and cleanup, --prune for cleanup alone."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--send", action="store_true")
        group.add_argument("--prune", action="store_true")
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        if not 1 <= options["limit"] <= 1000:
            raise CommandError("--limit must be between 1 and 1000.")
        if options["send"] and settings.DEBUG:
            raise CommandError("Conversion dispatch is disabled in debug mode.")
        if options["send"] or options["prune"]:
            prune()
        if not options["send"]:
            self.stdout.write(f"{ready().count()} queued. No events sent.")
            return
        counts = Counter()
        with requests.Session() as session:
            providers = Providers(session)
            for item in ready().select_related("consent")[:options["limit"]]:
                counts[deliver(item, providers)] += 1
        self.stdout.write(
            f"Accepted {counts['accepted']}. Rescheduled {counts['retry']}. "
            f"Discarded {counts['discarded']}. Failed {counts['failed']}."
        )
        if counts["failed"]:
            raise CommandError("One or more conversion deliveries failed. Review the status codes.")
