from allauth.account.forms import ResetPasswordForm
from django import forms
from django.contrib.auth import get_user_model


class PrimaryResetForm(ResetPasswordForm):
    def clean_email(self):
        # A pending change of address must not grant recovery rights.
        email = super().clean_email()
        self.users = [user for user in self.users if user.email.lower() == email.lower()]
        return email


class ProfileForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ("first_name", "last_name")
        widgets = {
            "first_name": forms.TextInput(attrs={"autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"autocomplete": "family-name"}),
        }
