# Email and newsletters

## Try it locally

In debug mode, account messages and newsletters go to the server console.
To read them in files, add `DJANGO_DEV_FILE_MAIL=1` to the local `.env` and
restart the server. Open the latest log under the ignored `.local-mail/`
directory. Protect these files and remove them after testing because they can
contain account access links. Never serve this directory or include it in backups.
Debug mode never sends to Resend.

1. Open `/newsletter/`, enter a test address, tick the consent box and request a link.
2. Open the confirmation link from the local preview. Press **Confirm subscription** within 24 hours.
3. Use a staff account to open **Newsletter → Campaigns** at `/admin/`.
   To create a local administrator, run `python manage.py createsuperuser` in
   the activated environment. Use a valid email and complete verification.
4. Enter a subject and plain-text message. Select **Save and continue editing**,
   then **Review saved draft**. Check the sender, footer, message and recipient
   count. Tick the approval box and select **Queue local preview**.
5. Run `python manage.py deliver_newsletters --limit 100`. Inspect the preview,
   then follow the unsubscribe link and confirm. A second batch skips completed rows.

Only confirmed newsletter opt-ins receive campaigns. Creating an account or
paying for a plan does not subscribe a customer. Leaving the newsletter does
not stop security, account or billing notices.

## Configure production

Set a verified sending address in `DJANGO_DEFAULT_FROM_EMAIL` and a send-only
Resend key in `RESEND_API_KEY`. Production account email uses the
[Resend transactional API](https://resend.com/docs/api-reference/emails/send-email).
Use a dedicated Resend environment. Keep click tracking off for account links.

Production requires an independent `NEWSLETTER_SIGNING_KEY` of at least 50
characters, even during a pause. Generate one with
`python -c "import secrets; print(secrets.token_urlsafe(64))"` and store it
in a secret manager. Rotation requires a migration for suppression fingerprints
and existing signed links.

To offer newsletters, also set the following.

* `NEWSLETTER_ENABLED=true` turns on signup and the campaign queue.
* `NEWSLETTER_SENDER_ADDRESS` supplies the organisation’s postal address in every issue.
* `RESEND_WEBHOOK_SECRET` is the endpoint signing secret. Register
  `https://your-domain.example/newsletter/resend/` for
  `email.bounced`, `email.complained` and `email.suppressed`. Match the host to
  `DJANGO_SITE_URL`. The [Resend verifier](https://resend.com/docs/webhooks/verify-webhooks-requests)
  checks the raw request and timestamp. Keep server clocks synchronised.
  Repeat events are safe. Suppression applies conservatively to all bounce types.

Review the sender identity, consent wording and retention policy before launch.
Verify a real test-domain delivery and check that the sender signs the unsubscribe
headers. Each issue has a signed human unsubscribe link and
[one-click unsubscribe headers](https://resend.com/docs/dashboard/emails/add-unsubscribe-to-transactional-emails).
Opening the link never changes consent. A valid one-click POST stops newsletter
delivery immediately. Retain the original domain and routes for older issues.
Avoid logging signed links or passing them to analytics tools.

## Operate the queue

Grant trusted editors the campaign add, view and change permissions.
Approvers also need **Can approve and queue newsletter campaigns**.
The review expires after 15 minutes and must be repeated if the content or
audience changes. Approval freezes the campaign. Each delivery rechecks the
original consent before sending. Local preview rows cannot become live sends.

Schedule `python manage.py deliver_newsletters --limit 100` every few minutes
on a single worker with the same PostgreSQL database and settings as the site.
The worker also removes plaintext addresses from pending signups older than
48 hours. Keep the job running while paused to perform that cleanup.
Monitor exit codes and the **Deliveries** admin list. An accepted API request
does not guarantee inbox delivery.

A crashed worker’s lease expires in five minutes. Transient failures retry
with backoff and a [stable Resend idempotency key](https://resend.com/docs/dashboard/emails/idempotency-keys).
Retries stop after seven attempts or 23 hours from the first attempt.
Investigate rejected or uncertain rows against Resend’s logs before considering
any manual follow-up. Never resend an entire campaign to repair one delivery.
To pause, stop the scheduler and set `NEWSLETTER_ENABLED=false` on every process.
Unsubscribe requests and signed provider events remain available.

## Erasure and retention

The erasure service suppresses existing subscriptions for verified addresses
before removing their account. It creates no new records for non-subscribers.
Local opt-out, bounce, complaint and erasure remove the plaintext
newsletter address. A keyed fingerprint, status, timestamps and pseudonymous
delivery history remain to prevent repeat mail and support reconciliation.
Treat these records as sensitive. Limit admin access, review retention and
handle outstanding requests about non-account subscribers separately.
Review provider logs, exports, backups and previously delivered messages
under your own retention process. Local erasure cannot withdraw a submitted
message or delete a provider's records.
