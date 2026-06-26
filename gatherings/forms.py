from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Gathering, Participation


class GatheringForm(forms.ModelForm):
    class Meta:
        model = Gathering
        fields = [
            "game_system",
            "campaign",
            "gathering_date",
            "registration_deadline",
            "minimum_players",
            "location",
            "discord_webhook",
            "post_to_discord",
        ]
        widgets = {
            "gathering_date": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "registration_deadline": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }

    def clean(self):
        cleaned = super().clean()
        gathering_date = cleaned.get("gathering_date")
        deadline = cleaned.get("registration_deadline")
        if gathering_date and deadline and deadline >= gathering_date:
            self.add_error("registration_deadline", _("The registration deadline must be before the gathering date."))
        return cleaned


class ParticipationForm(forms.ModelForm):
    class Meta:
        model = Participation
        fields = ["nickname", "email", "notifications_enabled"]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("notifications_enabled") and not cleaned.get("email"):
            self.add_error("email", _("Email is required when notifications are enabled."))
        return cleaned
