"""Local erasure after an operator has resolved Stripe retention and cancellation."""

from django.utils import timezone

from .models import BillingAccount, InvoicePaid


def prepare_erasure(user):
    # The caller holds the user lock, has checked Stripe (including any open
    # Checkout URL), and deletes the user within this same transaction.
    accounts = BillingAccount.objects.select_for_update().filter(user=user)
    now = timezone.now()
    for account in accounts:
        if (
            account.status
            or account.checkout_id
            or (account.paid_until and account.paid_until > now)
            or (account.checkout_lock_until and account.checkout_lock_until > now)
        ):
            return False
    InvoicePaid.objects.filter(user=user).delete()
    accounts.delete()
    return True
