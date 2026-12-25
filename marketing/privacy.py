from .models import Attribution, Conversion


def withdraw_consent(consent_ids):
    for model in (Attribution, Conversion):
        model.objects.filter(consent_id__in=consent_ids).delete()


def erase_for_user(user):
    for model in (Attribution, Conversion):
        model.objects.filter(consent__user=user).delete()
