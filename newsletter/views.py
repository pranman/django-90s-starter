import logging

from allauth.account.adapter import get_adapter
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.signing import BadSignature
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods, require_POST
from resend import Webhooks

from . import consent
from .forms import SignupForm
from .mail import DeliveryError

logger = logging.getLogger(__name__)


def _rate_limited(request, address):
    ip = get_adapter().get_client_ip(request)
    ip_key = "newsletter:ip:" + consent.fingerprint(ip, "ip")
    cache.add(ip_key, 0, 60)
    try:
        if cache.incr(ip_key) > 10:
            return True
    except ValueError:  # The 60-second bucket expired between operations.
        cache.add(ip_key, 1, 60)
    return not cache.add("newsletter:mail:" + consent.fingerprint(address), 1, 60)


@require_http_methods(["GET", "POST"])
def signup(request):
    if not settings.NEWSLETTER_ENABLED:
        return render(request, "newsletter/result.html", {"state": "paused"}, status=503)
    form = SignupForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        email = form.cleaned_data["email"]
        if not _rate_limited(request, email):
            try:
                consent.request_confirmation(email)
            except DeliveryError:
                # An identical response protects the existing subscription list.
                logger.warning("Newsletter confirmation could not be submitted.")
        return redirect("newsletter:requested")
    return render(request, "newsletter/join.html", {"signup_form": form})


@require_http_methods(["GET", "POST"])
def confirm(request, token):
    if not settings.NEWSLETTER_ENABLED:
        return render(request, "newsletter/result.html", {"state": "paused"}, status=503)
    try:
        identifier = consent.read_token("confirm", token)
    except (BadSignature, ValueError):
        return render(request, "newsletter/result.html", {"state": "invalid"}, status=400)
    if request.method == "GET":
        return render(request, "newsletter/result.html", {"state": "confirm"})
    if not consent.confirm_subscription(identifier):
        return render(request, "newsletter/result.html", {"state": "invalid"}, status=400)
    return render(request, "newsletter/result.html", {"state": "confirmed"})


@csrf_protect
def _interactive_unsubscribe(request, identifier):
    if request.method == "GET":
        return render(request, "newsletter/result.html", {"state": "unsubscribe"})
    consent.unsubscribe(identifier)
    return render(request, "newsletter/result.html", {"state": "stopped"})


@csrf_exempt
@require_http_methods(["GET", "POST"])
def unsubscribe(request, token):
    # Mail clients POST a signed, single-address capability without cookies.
    # Browsers receive a CSRF-protected confirmation form, even for signed links.
    try:
        identifier = consent.read_token("unsubscribe", token)
    except (BadSignature, ValueError):
        return HttpResponseBadRequest("Invalid unsubscribe link.")
    if request.method == "POST" and request.POST.get("List-Unsubscribe") == "One-Click":
        consent.unsubscribe(identifier)
        return HttpResponse(status=200)
    return _interactive_unsubscribe(request, identifier)


@csrf_exempt
@require_POST
def webhook(request):
    if not settings.RESEND_WEBHOOK_SECRET:
        return HttpResponse(status=503)
    try:
        event = Webhooks.verify({
            "payload": request.body.decode("utf-8"),
            "headers": {k: request.headers.get("svix-" + k) for k in ("id", "timestamp", "signature")},
            "webhook_secret": settings.RESEND_WEBHOOK_SECRET,
        })
        kind = event["type"]
        if kind not in {"email.bounced", "email.complained", "email.suppressed"}:
            return HttpResponse(status=204)
        recipients = event["data"]["to"]
        if not isinstance(recipients, list) or not recipients:
            return HttpResponseBadRequest()
        for email in recipients:
            validate_email(email)
    except (ValidationError, ValueError, KeyError, TypeError):
        return HttpResponseBadRequest()
    with transaction.atomic():
        for email in sorted(set(recipients)):
            consent.suppress(email, kind)
    return HttpResponse(status=204)
