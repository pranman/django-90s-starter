"""Forward consent forms only to known pages without query strings or tokens."""

from django.urls import Resolver404, resolve, reverse

POPUP_PAGES = {
    "home", "workspace", "pro", "billing:plans", "regions:select",
    "accounts:signup", "accounts:login", "accounts:profile",
    "account_email", "account_change_password", "account_reset_password",
}
RETURN_PAGES = POPUP_PAGES | {
    "privacy:preferences", "privacy:policy", "privacy:cookies", "privacy:terms",
}


def return_path(name):
    return reverse(name if name in RETURN_PAGES else "privacy:preferences")


def consent_redirect(path):
    # Always reverse from a known view name, even for a manually supplied POST.
    try:
        name = resolve(path).view_name
    except Resolver404:
        name = None
    return return_path(name)
