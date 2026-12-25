"""Called before erasure removes verified addresses from the account."""
from allauth.account.models import EmailAddress
from django.db import transaction

from .consent import suppress


@transaction.atomic
def erase_for_user(user):
    addresses = EmailAddress.objects.filter(user=user, verified=True).order_by("email")
    for address in addresses.values_list("email", flat=True):
        suppress(address, "erasure")
