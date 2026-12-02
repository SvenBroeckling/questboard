from django import forms
from django.utils.translation import gettext_lazy as _
from django_registration.forms import RegistrationForm

from .models import User


class QuestBoardRegistrationForm(RegistrationForm):
    def __init__(self, *args, invitation=None, **kwargs):
        self.invitation = invitation
        super().__init__(*args, **kwargs)
        # The model default "unknown" is not a name to offer anybody.
        self.initial["name"] = ""
        self.fields["name"].widget.attrs["placeholder"] = _("e.g. Mara")
        if invitation and invitation.email:
            self.fields["email"].initial = invitation.email
            self.fields["email"].disabled = True

    def clean_email(self):
        email = self.cleaned_data["email"]
        if self.invitation and self.invitation.email and email.casefold() != self.invitation.email.casefold():
            raise forms.ValidationError(_("Use the email address this invitation was sent to."))
        return email

    class Meta(RegistrationForm.Meta):
        model = User
        fields = ["username", "name", "email"]


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = [
            "name",
            "avatar",
            "location",
            "description",
            "is_public",
            "notify_by_email",
            "notify_by_discord",
            "remind_before_deadline",
            "remind_before_gathering",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
        }


class EmailChangeForm(forms.Form):
    email = forms.EmailField(label=_("New email address"))

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"]
        if email.lower() == self.user.email.lower():
            raise forms.ValidationError(_("Enter a different email address."))
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(_("A user with that email address already exists."))
        return email
