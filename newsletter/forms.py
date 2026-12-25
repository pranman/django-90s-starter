from django import forms


class SignupForm(forms.Form):
    email = forms.EmailField(max_length=254, widget=forms.EmailInput(attrs={
        "autocomplete": "email",
        "placeholder": "you@example.com",
    }))
    consent = forms.BooleanField(required=True)
