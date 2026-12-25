# Taking a subscription app live

Start from a clean checkout with separate staging and live environments. Keep the local development database and mail previews on your machine. Use [the settings list](../.env.example) to configure the web process, management commands and scheduled workers identically.

## Prepare the service

1. Choose the application name, replace the demo and update the links, support mailbox and [policy drafts](../privacy/README.md). Assign a reviewer for deletion requests. Decide who can approve mail. Protect admin access at the edge, ideally with multi-factor authentication.
2. Use separate randomly generated values for `DJANGO_SECRET_KEY` and `NEWSLETTER_SIGNING_KEY`. Generate each with `python -c "import secrets; print(secrets.token_urlsafe(64))"`. Store them in your deployment secret manager. Keep the newsletter key even during a pause so historical unsubscribe links and suppression records still work.
3. Set `DJANGO_DEBUG=false`, your public HTTPS origin in `DJANGO_SITE_URL` and its hostname in `DJANGO_ALLOWED_HOSTS`. Protect PostgreSQL and Redis on a private network with authentication and verified TLS. Set `DJANGO_DATABASE_URL` and `DJANGO_CACHE_URL`. Give each deployment a separate Redis database. Restrict Redis writes to trusted services.
4. Verify the [Resend sending domain, account messages and webhook](newsletter.md). Configure [Stripe](../billing/README.md) in a sandbox first. Keep the advertising switches off until you have reviewed each data recipient, tested the consent choices and configured [conversion reporting](../marketing/README.md).
5. In a clean virtual environment on the target host, install [the locked dependencies](../requirements.txt) and the production application server chosen for your platform. Review pending migrations, back up the database and run the release steps.

```sh
python -m pip install --require-hashes -r requirements.txt
python -m pip check
python manage.py check --deploy
python manage.py migrate --plan
python manage.py migrate --noinput
python manage.py collectstatic --noinput
```

Run a managed WSGI server with `config.wsgi:application` or ASGI server with `config.asgi:application`. Keep upstream ports private. Configure the HTTPS proxy to reject unknown hosts, limit request rates and size, and strip untrusted forwarding headers. Only set `DJANGO_TRUST_X_FORWARDED_PROTO` and `ALLAUTH_TRUSTED_PROXY_COUNT` when the proxy enforces that trust boundary. Verify the client address used for throttling. Scrub signed paths, query strings, account details and request bodies from logs. Keep webhook requests intact for signature verification.

Review all [Django deployment warnings](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/). Increase HSTS gradually after verifying HTTPS. Evaluate subdomains and preload separately. CI uses a synthetic example domain to exercise strict settings.

## Keep page loads small

Serve the collected `staticfiles/` directory at `/static/` with a static server or CDN. Enable compression for static text assets. Give fingerprinted filenames a long cache lifetime and keep old versions available during rollouts. Respect the application’s private, no-store response headers. Never expose the checkout directory, local mail, secrets or the database.

The [homepage regression test](../pages/tests.py) requires zero database queries for the default anonymous page, no outbound HTTP and under 32 KiB of HTML. Signed-in and consented visitors can require database reads. Measure representative traffic against staging. Track response latency, database connections, cache availability, webhook errors and queue age before choosing a worker count.

## Schedule background work

Use your platform scheduler with the same environment as the web process. Stagger these jobs and alert on failures. The following are starting intervals.

| When | Management command | Effect |
| --- | --- | --- |
| Every few minutes | `deliver_newsletters --limit 100` | Processes approved campaigns. Also removes stale pending addresses while paused. |
| Every minute when explicitly enabled | `dispatch_conversions --send --limit 100` | Sends eligible events. Omit both options to count queued events without sending. |
| Periodically when billing is configured | `sync_billing` | Reconciles local entitlements from Stripe. Monitor and replay missed invoice events separately. |
| Daily | `clearsessions` and `dispatch_conversions --prune` | Clears expired sessions and stale conversion data. |
| Daily after retention review | `prune_privacy --apply --closed-days 90` | Removes eligible records. Preview with `prune_privacy` and choose an appropriate period first. |

Run each with `python manage.py` followed by the command. Check the [privacy queue and provider records](../privacy/README.md) daily. Keep restricted backups and rehearse recovery. Reapply withdrawals and erasures before opening a restored database to traffic or resuming jobs.

## Verify the release

- Use a controlled test mailbox to verify signup, email change, reset, campaign approval, delivery and unsubscribe. Check bounce and complaint handling with provider test data.
- Exercise a signed Stripe webhook, payment failure, recovery and cancellation. Check that unrelated accounts cannot access paid downloads. Verify the currency of each advertised price.
- Check refusal, selective consent, withdrawal and a deletion request end to end. Inspect ad diagnostics only with approved test data and a dedicated test destination. Measure actual delivery independently of API acceptance.
- Use separate live keys only after the service, prices, portal settings, consent text and operational processes are approved. Review [security guidance](../SECURITY.md) before opening traffic.
