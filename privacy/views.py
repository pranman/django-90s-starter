from allauth.account.decorators import reauthentication_required
from django import forms
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required, permission_required
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from .erasure import ReviewBlocked, open_request, resolve, withdraw_request
from .models import ErasureRequest
from .services import revision, set_choices


@require_POST
def consent(request):
    action = request.POST.get("action")
    if action not in {"accept", "reject", "save"}:
        return redirect("privacy:preferences")
    if action != "reject" and request.POST.get("revision") != revision():
        messages.warning(request, "Cookie options changed. Please check your choices again.")
        return redirect("privacy:preferences")
    destination = request.POST.get("next", "")
    if not destination.startswith("/") or not url_has_allowed_host_and_scheme(
        destination, allowed_hosts=set(), require_https=True
    ):
        destination = reverse("privacy:preferences")
    response = redirect(destination)
    set_choices(
        request,
        response,
        advertising=action == "accept" or (action == "save" and request.POST.get("advertising") == "on"),
        analytics=action == "accept" or (action == "save" and request.POST.get("analytics") == "on"),
    )
    messages.success(request, "Cookie preferences saved.")
    return response


@login_required
@require_http_methods(["GET", "POST"])
@reauthentication_required(allow_get=True)
def erase(request):
    if request.method == "POST":
        if request.POST.get("action") == "withdraw":
            if withdraw_request(request.user):
                messages.success(request, "Deletion request withdrawn. Optional tracking stays off.")
        elif request.POST.get("action") == "request" and request.POST.get("confirm") == "on":
            open_request(request.user)
            response = redirect("privacy:erase")
            set_choices(request, response)
            return response
        else:
            messages.error(request, "Confirm your choice before requesting account deletion.")
        return redirect("privacy:erase")
    pending = ErasureRequest.objects.filter(user=request.user).first()
    return render(request, "privacy/erase.html", {"pending": pending})


class ReviewForm(forms.Form):
    state = ErasureRequest.State
    outcome = forms.ChoiceField(choices=[
        ("", "Choose an outcome"),
        (state.ERASED, state.ERASED.label),
        (state.PARTIAL, state.PARTIAL.label),
        (state.DECLINED, state.DECLINED.label),
    ])
    verified = forms.BooleanField(label="I checked identity, authority and retention obligations.")
    processors = forms.BooleanField(
        label="I reviewed subscription, processor, backup and recipient records and handled all required actions."
    )
    communicated = forms.BooleanField(
        label="I documented the outcome and explained any exceptions, retention and rights to the requester."
    )


@staff_member_required
@permission_required("privacy.review_erasure", raise_exception=True)
@require_http_methods(["GET", "POST"])
@reauthentication_required(allow_get=True)
def review(request, pk):
    case = get_object_or_404(ErasureRequest.objects.select_related("user"), pk=pk)
    if case.notification_failed:
        if request.method == "POST" and request.POST.get("notification_handled") == "on":
            ErasureRequest.objects.filter(pk=pk, notification_failed=True).update(
                notification_failed=False
            )
            messages.info(request, "Notification follow-up complete.")
            return redirect("privacy:review", pk=pk)
        return render(request, "privacy/review.html", {"case": case})
    if not case.user_id:
        messages.info(request, "This request has already closed.")
        return redirect("admin:privacy_erasurerequest_changelist")
    form = ReviewForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            processed = resolve(case.pk, request.user, form.cleaned_data["outcome"])
        except ReviewBlocked as exc:
            form.add_error(None, str(exc))
        except ProtectedError:
            form.add_error(None, "Related records still need review. No erasure was committed.")
        else:
            messages.info(request, "Request closed." if processed else "This request has already closed.")
            return redirect("admin:privacy_erasurerequest_changelist")
    return render(request, "privacy/review.html", {"case": case, "form": form})
