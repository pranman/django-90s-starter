from allauth.account.signals import password_changed, password_set
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from .models import AccountSession
from .services import link_consent


@receiver(password_changed)
@receiver(password_set)
@receiver(user_logged_in)
def index_session(sender, request, user, **kwargs):
    if request is None or not hasattr(request, "session") or not user.is_authenticated:
        return
    if request.session.session_key is None:
        request.session.save()
    AccountSession.objects.update_or_create(
        session_id=request.session.session_key, defaults={"user": user},
    )
    if hasattr(request, "user"):
        link_consent(request, user)
