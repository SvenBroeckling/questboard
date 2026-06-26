from django import forms
from django_registration.forms import RegistrationForm

from .models import User


class QuestBoardRegistrationForm(RegistrationForm):
    class Meta(RegistrationForm.Meta):
        model = User


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = [
            "email",
            "discord_webhook",
            "avatar",
            "location",
            "description",
            "notify_by_email",
            "notify_by_discord",
            "remind_before_deadline",
            "remind_before_gathering",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
        }
