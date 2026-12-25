# Measuring verified signups and paid subscriptions

Measurement is optional and off by default. This app uses a database queue and server-side API requests. No browser advertising tags, pixels, product catalogue or shipping fields are needed.

| Business event | Google Ads action | Meta event | Trigger |
| --- | --- | --- | --- |
| Signup | Signup | `CompleteRegistration` | A new account verifies its first address in the same consenting browser within 24 hours |
| New subscription | Purchase | `Purchase` | Stripe confirms a positive first payment for a live, matched subscription |
| Automatic renewal | Purchase | `Purchase` | A positive renewal payment with `TRACK_SUBSCRIPTION_RENEWALS=true` and a still-valid checkout grant |

The purchase value is the actual [Stripe amount paid](https://docs.stripe.com/currencies) in major units and the invoice currency. Test-mode, unpaid and zero-value invoices never generate ad events. Upgrades, refunds, chargebacks, free trials and externally created subscriptions need separate policies. Review [Stripe configuration](../billing/README.md) before enabling payments.

Each initial or renewal invoice must carry the reference from the exact consenting Checkout. A matching customer and price alone cannot trigger advertising. Missing, stale or mismatched references leave subscription access and invoice recording unchanged. The worker never sends this Checkout reference to an ad provider.

## Configure a provider

Keep the flags in [the environment example](../.env.example) off while developing. Before enabling advertising, review notices, consent wording, provider terms, account permissions, retention and deletion procedures for your service and markets. Configure an HTTPS `DJANGO_SITE_URL` and a separate database per environment. Use a secret manager for credential values.

### Google Ads

1. Enable the Data Manager API in Google Cloud. Configure an [OAuth web client](https://developers.google.com/identity/protocols/oauth2/web-server) and obtain offline access from a user authorised for the intended Ads account. Request the [Data Manager scope](https://developers.google.com/data-manager/api/reference/rest/v1/events/ingest) `https://www.googleapis.com/auth/datamanager`. Set `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` and `GOOGLE_OAUTH_REFRESH_TOKEN`.
2. Follow [Google's event setup](https://developers.google.com/data-manager/api/devguides/events/google-ads/offline/send-events). Use two distinct `UPLOAD_CLICKS` actions for signups and paid subscriptions. Set their numeric IDs in `GOOGLE_ADS_SIGNUP_ACTION_ID` and `GOOGLE_ADS_PURCHASE_ACTION_ID`. Configure variable purchase values. Check eligibility and accepted customer data terms for enhanced conversions for leads.
3. Set `GOOGLE_ADS_CUSTOMER_ID` to the ten digits of the account owning the actions. Set `GOOGLE_ADS_LOGIN_CUSTOMER_ID` only for access through a manager. Enable `GOOGLE_ADS_ENABLED=true`.

The app sends a [normalised email hash](https://developers.google.com/data-manager/api/devguides/concepts/formatting) and any eligible Google click identifier. It sets the [consent fields](https://developers.google.com/data-manager/api/reference/rest/v1/Consent) to permit measurement and deny personalisation. A first landing before consent contributes no click ID. Matching from email alone depends on Ads configuration and eligibility.

### Meta

In Events Manager, configure the dataset for the site and create a [Conversions API token](https://developers.facebook.com/docs/marketing-api/conversions-api/using-the-api/). Set `META_PIXEL_ID` to its numeric pixel or dataset ID, `META_CAPI_ACCESS_TOKEN` to its private token and `META_CAPI_ENABLED=true`.

The app uses [Graph API v27.0](https://developers.facebook.com/docs/graph-api/guides/versioning/). Website events include a hashed email, browser user agent and a canonical signup or plans URL without query parameters. Missing browser information suppresses the website event. Automatic renewals use [system-generated events](https://developers.facebook.com/docs/marketing-api/conversions-api/parameters/server-event/) and omit browser information. The app sends no IP addresses, Meta cookies or page history.

## Run the worker

Run `python manage.py migrate` and test locally with `python manage.py test marketing billing privacy`. Tests mock external APIs. Use the provider dashboards to verify your actual credentials, action configuration and delivery diagnostics before relying on reporting.

Set `ADVERTISING_ENABLED=true` only once at least one provider is configured. Restart the web process and worker with identical settings. Consent must cover the enabled providers and renewal preference. Changing these settings requires a fresh choice. Stop workers and clear any outstanding queue for the old destination before changing advertising accounts.

```sh
# Show the number of due events without sending or modifying anything.
python manage.py dispatch_conversions

# Schedule every minute in production only. This transmits personal data.
python manage.py dispatch_conversions --send --limit 100

# Schedule cleanup even when delivery is paused.
python manage.py dispatch_conversions --prune
```

`--send` refuses to run in debug mode. Each job claims a row for two minutes and checks permission again before transmission. Network failures, 408, 429 and 5xx responses are retried with exponential backoff for up to nine attempts. Retries use the same opaque transaction or event ID. The delivery guarantee is at least once while eligible. Provider deduplication has limits. A crash after acceptance can cause a repeat request.

Monitor command exit status and counts. Inspect `Conversion` fields `provider`, `kind`, `state`, `last_status`, `attempts` and `reference` for failures and accepted request IDs. The worker drops the payload after success or terminal failure. API acceptance does not establish attribution. Check Google Ads diagnostics and Meta Events Manager. Never log payloads, request headers or secrets.

## Data handling

- Explicit advertising consent with a current receipt is required at signup or checkout and again at delivery. Withdrawal and account erasure remove local attribution and queue records. Review previously delivered events and any in-flight requests with the providers during erasure.
- Hashed emails still identify people. Restrict access to the database and backups. Scrub query parameters from proxy, application and monitoring logs, including requests before a choice is made.
- Eligible landing pages record only a validated `gclid`, `gbraid` or `wbraid` after permission. The worker clears click IDs at 30 days. Only clicks under 23 days old enter the seven-day delivery queue.
- Cleanup removes unconfirmed signup context after one day and checkout browser information after seven days. Queue records expire seven days after the event. A renewal link can last until consent expires or is revoked. Keep cleanup scheduled.
