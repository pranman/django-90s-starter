"""Shared destinations for cookie choices, sign-in and region changes."""

from django.conf import settings
from django.urls import NoReverseMatch, reverse

from billing import demo


def page_path(name):
    """Return a canonical path only for registered pages that need no arguments."""
    if not name:
        return None
    if name == "billing:demo":
        if not demo.enabled():
            return None
    elif name not in {"billing:plans", "accounts:profile"}:
        pages = settings.APP_PAGE_NAMES
        if not isinstance(pages, (tuple, list, set, frozenset)) or name not in pages:
            return None
    try:
        return reverse(name)
    except NoReverseMatch:
        # Ignore stale registrations and routes requiring a token or other argument.
        return None
