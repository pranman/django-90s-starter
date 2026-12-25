from django.conf import settings

from .navigation import POPUP_PAGES, return_path
from .services import current_consent, google_enabled, meta_enabled, renewals_enabled, revision


def consent(request):
    choice = current_consent(request)
    match = getattr(request, "resolver_match", None)
    name = match.view_name if match else None
    return {
        "consent": choice,
        "show_cookie_popup": (
            not choice.decided and request.method == "GET" and name in POPUP_PAGES
            and (name != "newsletter:signup" or settings.NEWSLETTER_ENABLED)
        ),
        "cookie_return_path": return_path(name, request.META.get("QUERY_STRING", "")),
        "analytics_available": settings.ANALYTICS_ENABLED,
        "advertising_available": google_enabled() or meta_enabled(),
        "google_available": google_enabled(),
        "meta_available": meta_enabled(),
        "track_renewals": renewals_enabled(),
        "privacy_contact": settings.PRIVACY_CONTACT_EMAIL,
        "notice_revision": revision(),
    }
