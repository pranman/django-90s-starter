from functools import cache

import pycountry
from django import forms

from .context import available_currencies


@cache
def countries():
    # Keep the name first so type-ahead works with native select controls.
    return [
        (item.alpha_2, f"{item.name} {item.flag}")
        for item in sorted(pycountry.countries, key=lambda item: item.name)
    ]


class RegionForm(forms.Form):
    country = forms.ChoiceField(label="Country or territory", choices=countries)
    currency = forms.ChoiceField(label="Preferred currency")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["currency"].choices = [
            (code, f"{code} · {pycountry.currencies.get(alpha_3=code).name}")
            for code in available_currencies()
        ]
