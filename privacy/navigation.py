"""Rebuild consent destinations from public route names, never arbitrary URLs."""

from urllib.parse import parse_qs, urlencode

from django.urls import Resolver404, resolve, reverse

from billing import demo
from config.navigation import page_path

POPUP_PAGES = {
    "regions:select", "newsletter:signup", "accounts:signup", "accounts:login",
    "account_email", "account_change_password", "account_reset_password",
}
RETURN_PAGES = POPUP_PAGES | {
    "privacy:preferences", "privacy:policy", "privacy:cookies", "privacy:terms",
}
RETURN_KEYS = {"accounts:login": "next", "accounts:signup": "next", "regions:select": "back"}


def popup_page(name):
    return name in POPUP_PAGES or page_path(name) is not None


def _view_name(path):
    try:
        return resolve(path).view_name
    except Resolver404:
        return None


def _single_value(query, key):
    try:
        requested = parse_qs(query, keep_blank_values=True, max_num_fields=32).get(key, [])
    except ValueError:
        return None
    return requested[0] if len(requested) == 1 else None


def return_path(name, query=""):
    if name not in RETURN_PAGES:
        path = page_path(name)
        if not path:
            return reverse("privacy:preferences")
        if query and name in {"billing:demo", "billing:plans"} and demo.enabled():
            code = _single_value(query, "currency")
            if code in demo.MONTHLY_PRICES:
                return f"{path}?currency={code}"
        return path
    path = reverse(name)
    key = RETURN_KEYS.get(name)
    target = _single_value(query, key) if key and query else None
    if not target:
        return path
    route = target if key == "back" else _view_name(target)
    canonical = page_path(route)
    if canonical and (key == "back" or target == canonical):
        target = route if key == "back" else canonical
        return path + "?" + urlencode({key: target}, safe="/:")
    return path


def consent_redirect(path):
    # Always reverse from a known view name, even for a manually supplied POST.
    base, _, query = path.partition("?")
    return return_path(_view_name(base), query)
