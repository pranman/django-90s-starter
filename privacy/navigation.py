"""Rebuild consent destinations from public route names, never arbitrary URLs."""

from urllib.parse import parse_qs, urlencode

from django.urls import Resolver404, resolve, reverse

POPUP_PAGES = {
    "home", "workspace", "pro", "billing:plans", "regions:select", "newsletter:signup",
    "accounts:signup", "accounts:login", "accounts:profile",
    "account_email", "account_change_password", "account_reset_password",
}
RETURN_PAGES = POPUP_PAGES | {
    "privacy:preferences", "privacy:policy", "privacy:cookies", "privacy:terms",
}
RETURN_KEYS = {"accounts:login": "next", "accounts:signup": "next", "regions:select": "back"}
DESTINATIONS = {"home", "workspace", "pro", "billing:plans", "accounts:profile"}


def return_path(name, query=""):
    if name not in RETURN_PAGES:
        return reverse("privacy:preferences")
    path = reverse(name)
    key = RETURN_KEYS.get(name)
    if not key or not query:
        return path
    try:
        requested = parse_qs(query, keep_blank_values=True, max_num_fields=32).get(key)
    except ValueError:
        return path
    for route in DESTINATIONS:
        target = route if key == "back" else reverse(route)
        if requested == [target]:
            # A single canonical destination, with no nested query or fragment.
            return path + "?" + urlencode({key: target}, safe="/:")
    return path


def consent_redirect(path):
    # Always reverse from a known view name, even for a manually supplied POST.
    base, _, query = path.partition("?")
    try:
        name = resolve(base).view_name
    except Resolver404:
        name = None
    return return_path(name, query)
