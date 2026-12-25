# Django 90s

[![Verify starter](https://github.com/pranman/django-90s-starter/actions/workflows/verify.yml/badge.svg)](https://github.com/pranman/django-90s-starter/actions/workflows/verify.yml)
[![License MIT](https://img.shields.io/badge/license-MIT-a1edd7)](LICENSE)

A retro Django starter template for subscription apps. It pairs a 90s desktop design with verified accounts, Stripe billing, a newsletter editor and a private workspace. All the art, CSS and JavaScript ship locally. There is no Node or Tailwind build.

**[Use this template](https://github.com/pranman/django-90s-starter/generate)** · [Phone preview](docs/mobile.png) · [Cookie popup](docs/cookies.png) · [Build your own app](docs/customise.md) · [Stripe](billing/README.md) · [Email](docs/newsletter.md)

![The Dial-up home page with a smiling pixel computer, day trips, music recommendations and a theme picker](docs/home.png)

## Start locally

Create a repository using the template, clone it, then run these commands from its root with Python 3.12, 3.13 or 3.14. Use `python3` on macOS or Linux and `py` on Windows if needed.

```sh
python bootstrap.py
python bootstrap.py dev
```

Open **[127.0.0.1:8000](http://127.0.0.1:8000/)**. Use `python bootstrap.py dev --port 8001` for another port. Stop with Ctrl+C.

Setup creates a virtual environment, installs pinned dependencies, generates a private local secret, migrates SQLite and runs Django checks. Repeat setup after pulling dependencies or migrations. It preserves the existing database and `.env`. Keep those files private.

### A five-minute tour

1. Try **Day trips** or **Music**. Switch to Peach or Night and enter a screen name. The theme stays in this tab. The greeting is temporary.
2. **Create account** with a test address. Open the verification link printed by the server, confirm, then sign in. To save local messages in private files instead, add `DJANGO_DEV_FILE_MAIL=1` to `.env` and restart. Check `.local-mail/` for the latest message.
3. **Save pick** adds an item to your workspace. Sign in as another user to see a separate list. Open **Plans → Try checkout** for a [card-free demo](docs/checkout.png) at £9.99, US$12.99 or €11.99 per month. To unlock the Pro export with a test subscription, follow the [Stripe sandbox walkthrough](billing/README.md#run-in-a-stripe-sandbox).
4. Use the flag at the top to change your country and currency. On your first visit, the cookie window offers **Essential**, **Analytics** and **Marketing**. Only essential storage starts on. Reopen the window from **Cookie settings** in the footer to review or withdraw your choices. Optional services stay off until configured, and changes to recipients require a fresh opt-in.
5. Sign up separately for the newsletter. Confirm the link in the local email. A staff member can then draft, review and queue a local preview in Django admin. [Try a campaign](docs/newsletter.md).

### Management commands

Activate the virtual environment with `source .venv/bin/activate` or `.venv\Scripts\Activate.ps1` in PowerShell, then run the commands below. The server and setup commands above do not require activation.

```sh
python manage.py createsuperuser
python manage.py setup_test_product
python manage.py test
python manage.py makemigrations --check --dry-run
python manage.py check
```

Use a valid email for the administrator and verify it through the same email flow. Visit [the local admin](http://127.0.0.1:8000/admin/). The product command previews monthly prices offline. Only the explicit `--create` option writes to a Stripe sandbox.

## What you can reuse

Starting fresh? [Build a paid app with the included example](docs/customise.md). For a project that already has users and billing, [bring the window layout into your existing Django app](docs/existing-app.md) one page at a time.

| Part | Included |
| --- | --- |
| Dial-up | Shared Django templates, original pixel art, responsive forms, keyboard focus and three palettes |
| Accounts | Email signup and confirmation, password reset, email changes, profile, sign-out and rate limits via django-allauth |
| Subscriptions | One recurring Pro plan, Stripe-hosted checkout and portal, signed webhooks, local entitlement checks and currency-specific prices |
| Newsletter | Double opt-in, staff drafts, approval, queued deliveries, Resend transactional API, one-click unsubscribe and bounce suppression |
| Privacy | Purpose-specific choices, withdrawal, account deletion requests, staff review and editable policy templates |
| Conversions | Consent-checked Google Ads Data Manager and Meta Conversions API reporting for verified signups and paid subscriptions. Renewals are optional |
| Sample product | A small curated directory of journeys and albums, personal saves and paid export. No external trip or music APIs |

## Before you launch

Use a fresh environment with a separate database. Debug mode is only for local development. Stripe is unconfigured and optional tracking is off by default. A production installation needs PostgreSQL, Redis, HTTPS, working email, background jobs and provider configuration. Run provider sandbox tests and review the policy templates for your own service before taking payments or sending messages.

Follow the [deployment checklist](docs/deployment.md) for settings, static assets and scheduled jobs. Review [privacy and deletion requests](privacy/README.md), [Google Ads and Meta setup](marketing/README.md) and [security guidance](SECURITY.md).

The [verification workflow](.github/workflows/verify.yml) covers setup, migrations, PostgreSQL, Redis and browser journeys. Application tests use mocked providers and disposable data. Provider credentials and real transactions are unnecessary for CI.

## License

[MIT](LICENSE). This project builds on [the Django Tailwind and daisyUI starter](https://github.com/pranman/django-tailwind-daisyui-template). Keep the original license notice when redistributing the code.
