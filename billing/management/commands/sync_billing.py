import stripe
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from billing import services
from billing.access import configured
from billing.models import BillingAccount


class Command(BaseCommand):
    help = "Refresh local subscriptions for this Stripe mode. Makes read-only Stripe API calls."

    def add_arguments(self, parser):
        parser.add_argument(
            "--customer", help="Refresh one cus_ ID and check any outstanding Checkout before erasure.",
        )

    def handle(self, *args, **options):
        if not configured():
            raise CommandError("Check the Stripe keys, price ID and mode.")
        accounts = BillingAccount.objects.filter(
            live=settings.STRIPE_LIVE_MODE, customer_id__isnull=False,
        )
        if options["customer"]:
            accounts = accounts.filter(customer_id=options["customer"])
        client = services.stripe_api()
        synced = failed = 0
        for account in accounts.iterator(chunk_size=100):
            try:
                services.sync_account(account, api=client)
                if options["customer"]:
                    services.reconcile_checkout(account, client)
                synced += 1
            except (services.BillingUnavailable, stripe.StripeError) as exc:
                failed += 1
                self.stderr.write(f"Account {account.pk} failed ({type(exc).__name__}).")
        if failed:
            raise CommandError(f"Refreshed {synced}. Failed {failed}.")
        if options["customer"] and not synced:
            raise CommandError("Customer not found for this Stripe mode.")
        self.stdout.write(f"Refreshed {synced} billing account(s).")
