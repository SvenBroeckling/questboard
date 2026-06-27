from datetime import datetime, timedelta

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import Gathering, Participation


class GatheringCreateForm(forms.ModelForm):
    gathering_date_day = forms.DateField(
        label=_("Gathering date"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    gathering_time = forms.TimeField(
        label=_("Gathering time"),
        widget=forms.TimeInput(attrs={"type": "time"}),
    )

    class Meta:
        model = Gathering
        fields = ["gm_name", "campaign"]
        labels = {
            "gm_name": _("Your name"),
            "campaign": _("Campaign name"),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if user and user.is_authenticated:
            self.fields.pop("gm_name")
        else:
            self.fields["gm_name"].initial = _("Sir Unknown")

    def clean(self):
        cleaned = super().clean()
        gathering_date_day = cleaned.get("gathering_date_day")
        gathering_time = cleaned.get("gathering_time")
        if gathering_date_day and gathering_time:
            gathering_date = datetime.combine(gathering_date_day, gathering_time)
            if timezone.is_naive(gathering_date):
                gathering_date = timezone.make_aware(gathering_date, timezone.get_current_timezone())
            cleaned["gathering_date"] = gathering_date
        return cleaned

    def save(self, commit=True):
        gathering = super().save(commit=False)
        if self.user and self.user.is_authenticated:
            gathering.gm_name = self.user.display_name
        gathering.gathering_date = self.cleaned_data["gathering_date"]
        gathering.registration_deadline = gathering.gathering_date - timedelta(days=3)
        gathering.minimum_players = 4
        gathering.game_system = "Custom RPG"
        if commit:
            gathering.save()
        return gathering


class GatheringAdminForm(forms.ModelForm):
    class Meta:
        model = Gathering
        fields = [
            "gm_name",
            "game_system",
            "campaign",
            "gathering_date",
            "registration_deadline",
            "minimum_players",
            "maximum_players",
            "location",
            "image",
            "discord_webhook",
            "post_to_discord",
            "discord_notify_participant_joined",
            "discord_notify_participant_left",
            "discord_notify_deadline",
            "discord_notify_gathering",
            "status",
        ]
        labels = {
            "gm_name": _("Your name"),
            "post_to_discord": _("Enabled"),
        }
        widgets = {
            "gathering_date": forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
            "registration_deadline": forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
            "image": forms.ClearableFileInput(attrs={"accept": "image/*"}),
            "discord_webhook": forms.URLInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if not (user and user.is_authenticated):
            self.fields.pop("image")

    def clean(self):
        cleaned = super().clean()
        gathering_date = cleaned.get("gathering_date")
        deadline = cleaned.get("registration_deadline")
        if gathering_date and deadline and deadline >= gathering_date:
            self.add_error("registration_deadline", _("The registration deadline must be before the gathering date."))
        minimum_players = cleaned.get("minimum_players")
        maximum_players = cleaned.get("maximum_players")
        if minimum_players and maximum_players and maximum_players < minimum_players:
            self.add_error("maximum_players", _("Maximum players must be at least the minimum players."))
        if cleaned.get("post_to_discord") and not cleaned.get("discord_webhook"):
            self.add_error("discord_webhook", _("A Discord webhook URL is required when Discord notifications are enabled."))
        return cleaned


class ParticipationForm(forms.ModelForm):
    class Meta:
        model = Participation
        fields = ["nickname", "email", "notifications_enabled"]
        labels = {
            "notifications_enabled": _("Notify me about changes"),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("notifications_enabled") and not cleaned.get("email"):
            self.add_error("email", _("Email is required when notifications are enabled."))
        return cleaned
