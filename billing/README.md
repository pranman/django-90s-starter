# Stripe subscriptions

The free workflow runs without credentials. Pro uses one recurring subscription per customer. Checkout and the customer portal are hosted by Stripe. Django never receives card numbers.

## Run in a Stripe sandbox

1. Create a dedicated Stripe sandbox. Create one product with a fixed recurring Price for each supported currency. Enable the [customer portal](https://docs.stripe.com/customer-management/integrate-customer-portal) for updating payments, viewing invoices and cancelling. Turn on [one subscription per customer](https://docs.stripe.com/payments/checkout/limit-subscriptions) as an extra guard. Leave product switching, usage billing and trials off.
2. [Sign into the Stripe CLI](https://docs.stripe.com/stripe-cli) and forward v1 snapshot events to the local server. Include the final slash. The CLI prints a **local** webhook signing secret.

   ```sh
   stripe listen --forward-to http://127.0.0.1:8000/billing/webhook/
   ```

3. Set the following variables in your private `.env` using sandbox values. For a single currency you can set `STRIPE_PRICE_ID` for the default currency instead of `STRIPE_PRICES`.

   ```dotenv
   DJANGO_SITE_URL=http://127.0.0.1:8000
   DEFAULT_COUNTRY=GB
   DEFAULT_CURRENCY=GBP
   STRIPE_LIVE_MODE=false
   STRIPE_SECRET_KEY=sk_test_REPLACE
   STRIPE_WEBHOOK_SECRET=whsec_REPLACE
   STRIPE_PRICES=GBP:price_REPLACE1,EUR:price_REPLACE2
   ```

4. Restart Django. Verify a new account, pick a currency and choose **Plans → Continue to Stripe**. Complete Checkout with a [Stripe test card](https://docs.stripe.com/testing), then check access at `/app/pro/`. Test cancellation, renewal, failed renewal and recovery. Synthetic CLI fixtures for unrelated customers are ignored. Automated tests use signed local fixtures and a mocked Stripe client.
5. Open the flag at the top of the page and switch currency. Confirm that an existing subscription keeps its original currency. The flag represents the country preference. The billing currency is a separate selection. Checkout collects a billing address. Configure applicable Stripe tax and legal settings before offering a paid plan.

## What grants access

Use `billing.access.has_paid_access(user)` in display logic. Protect **each** underlying feature and download with `@billing.access.paid_required`. Access is checked locally on every request. Never grant access from a browser redirect or a supplied session ID.

Stripe customer IDs are bound to a verified user and mode before Checkout. A checkout lease, persistent idempotency keys and reuse of open sessions protect against retries. Changing the selected price expires the previous open Checkout URL before a new one is issued. Customer IDs are never looked up by email. Changing account email does not update billing contact details automatically.

[Webhooks](https://docs.stripe.com/webhooks) enable access and revoke it. Register these snapshot events on the Stripe account itself, using the API version pinned by the Stripe SDK (`2026-12-16.endive` for stripe-python 17.2.0).

- `checkout.session.completed`, `customer.deleted`
- `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `customer.subscription.paused`, `customer.subscription.resumed`
- `invoice.paid`, `invoice.payment_failed`, `invoice.payment_succeeded`

The webhook verifies the raw request signature and mode, deduplicates event IDs and reads the customer's **current** subscriptions to handle reordered events. It grants access only for a single active matching price and currency with a paid latest invoice, until the earlier of period end or cancellation. An immediate cancellation, overdue payment, paused collection, conflicting subscriptions or failed webhook refresh suspends access. Refunds and disputes require an explicit business policy. Cancel the subscription in Stripe to revoke access immediately.

For positive, settled first and renewal invoices with a single matching price, `invoice.payment_succeeded` records the actual paid amount in minor units. The `billing.signals.invoice_paid` signal receives `sender=InvoicePaid, invoice=instance, checkout_key=uuid_or_none` inside the receipt transaction once per invoice. Receivers should enqueue permitted work there and perform network calls elsewhere.

Checkout sets a random per-session reference in `subscription_data.metadata.billing_checkout_ref`. [Stripe copies subscription metadata to each invoice](https://docs.stripe.com/metadata). The signal includes the local Checkout UUID only if the invoice snapshot matches the current reference. Legacy or externally created subscriptions without this marker retain normal access and payment recording. They cannot use a separate Checkout's advertising consent. Leave this field intact and avoid copying subscription metadata when creating a different subscription.

## Operations

- Configure the canonical HTTPS URL, production settings, corresponding live price IDs, live secret key, live endpoint signing secret and `STRIPE_LIVE_MODE=true` together. Keep sandbox and production databases separate. A test subscription unlocks Pro on a test instance. Never expose it as your paid production service.
- Use the default hosted Stripe domains. Enable secret-key permissions for creating customers, reading subscriptions and creating, inspecting and expiring Checkout sessions, plus creating portal sessions. Keep secrets out of templates, logs and source control.
- Stripe retries webhook failures. Monitor non-2xx responses. Schedule `python manage.py sync_billing` from the activated environment to reconcile periodically. Use `--customer cus_...` for a single customer. This updates access only. Replay failed invoice events via Stripe to recover missed purchase records. Run this before changing a price mapping. Removing a price revokes access for subscriptions on that price.
- This starter performs one bounded subscription lookup per relevant webhook and commits before acknowledging it. For bursts of renewals, move verified events to a durable worker queue with retries and preserve the same deduplication and ordering checks. Separate Stripe customers are assumed per app. This starter does not support Connect, metered usage, multiple tiers or mixed currencies on one subscription.

## Before account erasure

Review the customer in each Stripe mode, including any sessions created during network failures. Resolve cancellation, outstanding payments and retention obligations with the customer and operator. Wait for open sessions to expire or [expire them in Stripe](https://docs.stripe.com/api/checkout/sessions/expire) after approval.

Run `python manage.py sync_billing --customer cus_...` for each customer. This targeted check reads Stripe outside database locks. Once there is no active subscription, it clears the matching local Checkout ID only after verifying an expired session or a completed session whose subscription has ended. An open session, unverifiable response or concurrent update leaves the ID in place. Resolve the issue and rerun the command. The bulk sync skips this extra Checkout lookup.

Complete the external processor review before approving local erasure. The local hook blocks unresolved session IDs, creation in progress, outstanding subscriptions and remaining paid access. It clears local customer mappings and invoice history only after those holds are resolved. Neither the command nor the hook cancels or deletes anything in Stripe.
