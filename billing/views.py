import logging

import stripe
from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from regions.context import preferred_currency

from . import services
from .access import configured, has_paid_access
from .demo import MONTHLY_PRICES, PRODUCT_NAME, formatted_monthly_price
from .demo import enabled as _demo_enabled
from .models import BillingAccount

logger = logging.getLogger(__name__)


def _account(user):
    return BillingAccount.objects.filter(
        user=user, live=settings.STRIPE_LIVE_MODE, customer_id__isnull=False,
    ).first()


def _demo_product(request):
    codes = request.GET.getlist("currency")
    if request.method == "POST":
        submitted = request.POST.getlist("currency")
        if not submitted or (codes and codes != submitted):
            return None
        codes = submitted
    if not codes:
        preferred = preferred_currency(request)
        codes = [preferred if preferred in MONTHLY_PRICES else "GBP"]
    if len(codes) != 1 or codes[0] not in MONTHLY_PRICES:
        return None
    currency = codes[0]
    return {
        "name": PRODUCT_NAME,
        "currency": currency,
        "price": formatted_monthly_price(currency),
        "options": [(code, formatted_monthly_price(code)) for code in MONTHLY_PRICES],
    }


@never_cache
@require_safe
def plans(request):
    demo = None
    if _demo_enabled():
        demo = _demo_product(request)
        if not demo:
            return HttpResponseBadRequest("Choose a valid demo currency.")
    user = request.user
    return render(request, "billing/plans.html", {
        "demo": demo,
        "account": _account(user) if user.is_authenticated else None,
        "is_pro": has_paid_access(user),
        "configured": configured(),
        "live": settings.STRIPE_LIVE_MODE,
    })


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def demo(request):
    if not _demo_enabled():
        raise Http404
    product = _demo_product(request)
    if not product:
        return HttpResponseBadRequest("Choose a valid demo currency.")
    simulated = request.method == "POST"
    if simulated and (
        request.POST.getlist("action") != ["simulate"]
        or request.POST.keys() - {"action", "currency", "csrfmiddlewaretoken"}
        or request.FILES
    ):
        return HttpResponseBadRequest("Invalid demo request.")
    # The result exists only in this response. No billing or entitlement writes.
    return render(request, "billing/demo.html", {"demo": product, "simulated": simulated})


@never_cache
@login_required
@require_safe
def success(request):
    # Anyone can navigate here. Only the reconciled local grant is authoritative.
    if has_paid_access(request.user):
        return redirect("pro")
    return render(request, "billing/pending.html")


def _start_session(request, *, portal):
    if not configured():
        return HttpResponse("Billing is not configured.", status=503)
    user = request.user
    if not user.is_active or not EmailAddress.objects.filter(
        user=user, verified=True, primary=True, email__iexact=user.email,
    ).exists():
        return HttpResponse("Verify your email before managing billing.", status=403)

    # Share one fixed-window quota between Checkout and the customer portal.
    key = f"billing:sessions:{user.pk}"
    if not cache.add(key, 1, timeout=60):
        try:
            limited = cache.incr(key) > 10
        except ValueError:  # The window expired between add() and incr().
            limited = False
        if limited:
            return HttpResponse("Try again in a minute.", status=429, headers={"Retry-After": "60"})
    try:
        if portal:
            account = _account(user)
            if not account:
                return redirect("billing:plans")
            url = services.portal_url(account)
        else:
            url = services.checkout_url(user, preferred_currency(request), request=request)
    except services.PendingErasure:
        messages.error(request, "Withdraw your pending deletion request before subscribing.")
        return redirect("billing:plans")
    except services.AlreadySubscribed:
        messages.info(request, "You already have a subscription. Manage it in the billing portal.")
        return redirect("billing:plans")
    except (services.BillingUnavailable, stripe.StripeError) as exc:
        # Avoid logging Stripe bodies, customer information or session links.
        logger.warning("Failed to start billing session (%s)", type(exc).__name__)
        return HttpResponse("Billing is temporarily unavailable. Please try again.", status=503)
    return HttpResponseRedirect(url, status=303)


@never_cache
@require_POST
@login_required
def checkout(request):
    return _start_session(request, portal=False)


@never_cache
@require_POST
@login_required
def portal(request):
    return _start_session(request, portal=True)


@csrf_exempt
@require_POST
def webhook(request):
    if not configured():
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(
            request.body, request.headers.get("Stripe-Signature"), settings.STRIPE_WEBHOOK_SECRET,
        ).to_dict()
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponse(status=400)
    if (
        event.get("livemode") is not settings.STRIPE_LIVE_MODE
        or event.get("account")
        or event.get("context")
    ):
        return HttpResponse(status=400)
    try:
        services.process_event(event)
    except (services.BillingUnavailable, stripe.StripeError) as exc:
        logger.warning("Stripe reconciliation needs a retry (%s)", type(exc).__name__)
        return HttpResponse(status=503)
    return HttpResponse(status=200)
