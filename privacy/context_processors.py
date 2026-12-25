from django.conf import settings

from .services import current_consent, google_enabled, meta_enabled, renewals_enabled, revision


def consent(request):
    return {
        "consent": current_consent(request),
        "analytics_available": settings.ANALYTICS_ENABLED,
        "advertising_available": google_enabled() or meta_enabled(),
        "google_available": google_enabled(),
        "meta_available": meta_enabled(),
        "track_renewals": renewals_enabled(),
        "privacy_contact": settings.PRIVACY_CONTACT_EMAIL,
        "notice_revision": revision(),
    }
