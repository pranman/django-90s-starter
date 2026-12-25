"""Replaceable product views. Accounts and subscriptions live in their own apps."""

from dataclasses import asdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST, require_safe

from billing.access import has_paid_access, paid_required

from .catalog import COLLECTIONS, PICKS
from .models import SavedPick


@require_safe
def home(request):
    return render(request, "home.html", {"collections": COLLECTIONS})


def _picks(user):
    keys = SavedPick.objects.filter(user=user).values_list("key", flat=True)
    return [PICKS[key] for key in keys if key in PICKS]


@login_required
@require_safe
def workspace(request):
    return render(
        request,
        "workspace.html",
        {
            "picks": _picks(request.user),
            "is_pro": has_paid_access(request.user),
        },
    )


@login_required
@require_POST
def save(request, key):
    if key not in PICKS:
        raise Http404
    _, created = SavedPick.objects.get_or_create(user=request.user, key=key)
    messages.success(
        request, "Saved to your workspace." if created else "Already saved."
    )
    return redirect("workspace")


@login_required
@require_POST
def remove(request, key):
    SavedPick.objects.filter(user=request.user, key=key).delete()
    return redirect("workspace")


@paid_required
@require_safe
def pro(request):
    return render(request, "pro.html")


@paid_required
@require_POST
def export(request):
    response = JsonResponse({"picks": [asdict(pick) for pick in _picks(request.user)]})
    response["Content-Disposition"] = 'attachment; filename="my-picks.json"'
    response["Cache-Control"] = "private, no-store"
    return response
