"""Capture supported click IDs only on consented, successful landing pages."""

import re

from django.db import transaction
from django.utils import timezone

from privacy.models import ConsentReceipt
from privacy.services import current_consent, google_enabled

from .models import Attribution


class AttributionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (
            request.method == "GET" and response.status_code == 200
            and request.path_info in {"/", "/accounts/signup/", "/billing/"}
            and google_enabled()
        ):
            self._capture(request)
        return response

    def _capture(self, request):
        for kind in ("gclid", "gbraid", "wbraid"):
            value = request.GET.get(kind, "")
            if not re.fullmatch(r"[A-Za-z0-9_.~-]{1,256}", value):
                continue
            grant = current_consent(request)
            if grant.advertising and grant.id:
                with transaction.atomic():
                    valid = ConsentReceipt.objects.select_for_update().filter(
                        pk=grant.id, revoked_at__isnull=True, expires_at__gt=timezone.now(),
                    ).exists()
                    if valid:
                        Attribution.objects.update_or_create(
                            consent_id=grant.id, defaults={
                                "click_type": kind, "click_id": value, "clicked_at": timezone.now(),
                            },
                        )
            return
