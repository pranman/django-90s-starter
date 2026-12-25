"""Keep links and redirects inside the configured application."""

import logging
from urllib.parse import urlsplit

from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from newsletter.mail import DeliveryError

logger = logging.getLogger(__name__)


class AccountAdapter(DefaultAccountAdapter):
    def send_mail(self, template_prefix, email, context):
        try:
            super().send_mail(template_prefix, email, context)
        except (DeliveryError, OSError):
            # Keep the same response for existing and unknown addresses. A timeout
            # can follow acceptance, so offer the standard rate-limited retry path.
            logger.error("Account email delivery unconfirmed. Check the email provider.")

    def render_mail(self, template_prefix, email, context, headers=None):
        # Never put the incoming Host or its port in a verification/reset link.
        # Preserve allauth's paths, tokens and escaping.
        origin = urlsplit(settings.SITE_URL)
        context = {
            **context,
            "current_site": {"domain": origin.netloc, "name": settings.SITE_NAME},
        }
        for key in ("activate_url", "password_reset_url", "signup_url"):
            if context.get(key):
                context[key] = urlsplit(context[key])._replace(
                    scheme=origin.scheme, netloc=origin.netloc
                ).geturl()
        return super().render_mail(template_prefix, email, context, headers=headers)

    def format_email_subject(self, subject):
        return f"[{settings.SITE_NAME}] {subject}"

    def is_safe_url(self, url):
        # Only honour local absolute paths as post-authentication destinations.
        return url.startswith("/") and url_has_allowed_host_and_scheme(
            url, allowed_hosts=set(), require_https=True
        )

    def get_password_change_redirect_url(self, request):
        return reverse("accounts:profile")
