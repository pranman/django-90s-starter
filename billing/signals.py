from django.dispatch import Signal

# Fired once on creation, *inside* the receipt transaction. Receivers may
# enqueue consented work in the same database, but must not call ad networks.
invoice_paid = Signal()

# Local attribution hook before redirect, without disclosing the Checkout URL.
checkout_ready = Signal()
