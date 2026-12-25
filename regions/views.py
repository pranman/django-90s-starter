from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .context import preferences
from .forms import RegionForm

# Only navigate back to ordinary GET pages. Never propagate reset tokens,
# confirmation keys or arbitrary destinations into the preference form.
RETURN_VIEWS = {"home", "accounts:profile", "billing:plans", "workspace", "pro"}


@require_http_methods(["GET", "POST"])
def select_region(request):
    data = request.POST if request.method == "POST" else request.GET
    destination = data.get("back")
    if destination not in RETURN_VIEWS:
        destination = "home"
    if request.method == "POST" and request.POST.get("reset") == "1":
        request.session.pop("region_country", None)
        request.session.pop("region_currency", None)
        messages.success(request, "Country and currency reset to site defaults.")
        return redirect(destination)
    current = preferences(request)
    form = RegionForm(
        request.POST if request.method == "POST" else None,
        initial={"country": current["region_country"], "currency": current["region_currency"]},
    )
    if form.is_valid():
        request.session["region_country"] = form.cleaned_data["country"]
        request.session["region_currency"] = form.cleaned_data["currency"]
        messages.success(request, "Country and currency saved for this session.")
        return redirect(destination)
    return render(request, "regions/select.html", {
        "form": form, "back": destination,
        "expires_on_close": request.session.get_expire_at_browser_close(),
        "session_days": request.session.get_expiry_age() / 86400,
    })
