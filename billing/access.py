"""Public API for protecting paid features. No network calls on the read path."""

from functools import wraps

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .models import BillingAccount


def configured():
    mode = "live" if settings.STRIPE_LIVE_MODE else "test"
    if settings.STRIPE_LIVE_MODE and (settings.DEBUG or not settings.SITE_URL.startswith("https://")):
        return False
    return (
        settings.STRIPE_SECRET_KEY.startswith((f"sk_{mode}_", f"rk_{mode}_"))
        and settings.STRIPE_WEBHOOK_SECRET.startswith("whsec_")
        and settings.STRIPE_PRICE_ID.startswith("price_")
    )


def has_paid_access(user):
    if not user.is_authenticated or not user.is_active or not configured():
        return False
    return BillingAccount.objects.filter(
        user=user,
        user__emailaddress__verified=True,
        user__emailaddress__primary=True,
        live=settings.STRIPE_LIVE_MODE,
        customer_id__isnull=False,
        status="active",
        price_id=settings.STRIPE_PRICE_ID,
        paid_until__gt=timezone.now(),
    ).exists()


def paid_required(view):
    @never_cache
    @login_required
    @wraps(view)
    def guarded(request, *args, **kwargs):
        if not has_paid_access(request.user):
            return redirect("billing:plans")
        return view(request, *args, **kwargs)

    return guarded
