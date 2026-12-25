from functools import cache

import pycountry
from django import forms

from .context import available_currencies


@cache
def countries():
    return sorted(
        ((item.alpha_2, item.name) for item in pycountry.countries),
        key=lambda item: item[1],
    )


class RegionForm(forms.Form):
    country = forms.ChoiceField(label="Country or territory", choices=countries)
    currency = forms.ChoiceField(label="Preferred currency")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["currency"].choices = [
            (code, f"{code} · {pycountry.currencies.get(alpha_3=code).name}")
            for code in available_currencies()
        ]
