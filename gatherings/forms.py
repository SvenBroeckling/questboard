from datetime import datetime, time, timedelta

from django import forms
from django.forms import formset_factory
from django.utils import formats
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from fellowships.models import Fellowship, FellowshipMembership

from .models import Gathering, Participation, SchedulingDateSuggestion


class GatheringCreateForm(forms.ModelForm):
    gathering_date_day = forms.DateField(
        label=_("Gathering date"),
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    gathering_time = forms.TimeField(
        label=_("Gathering time"),
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
        required=False,
    )

    class Meta:
        model = Gathering
        fields = ["gm_name", "session_name", "fellowship"]
        labels = {
            "gm_name": _("Your name"),
            "session_name": _("Session name"),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if user and user.is_authenticated:
            self.fields.pop("gm_name")
            self.fields["fellowship"].queryset = Fellowship.objects.filter(
                memberships__user=user,
                memberships__membership_type__in=[
                    FellowshipMembership.Type.ADMIN,
                    FellowshipMembership.Type.GM,
                ],
                closed_at__isnull=True,
            ).distinct()
            self.fields["fellowship"].empty_label = _("No Fellowship")
        else:
            self.fields["gm_name"].initial = _("Sir Unknown")
            self.fields.pop("fellowship")

    def clean(self):
        cleaned = super().clean()
        return cleaned

    def save(self, commit=True):
        gathering = super().save(commit=False)
        if self.user and self.user.is_authenticated:
            gathering.gm_name = self.user.display_name
        gathering.gathering_day = self.cleaned_data["gathering_date_day"]
        gathering.gathering_time = self.cleaned_data.get("gathering_time")
        starts_at = datetime.combine(gathering.gathering_day, gathering.gathering_time or time.min)
        if timezone.is_naive(starts_at):
            starts_at = timezone.make_aware(starts_at, timezone.get_current_timezone())
        gathering.registration_deadline = starts_at - timedelta(days=3)
        gathering.minimum_players = 4
        gathering.game_system = "Custom RPG"
        gathering.status = Gathering.Status.OPEN
        if commit:
            gathering.save()
        return gathering


class FixedFellowshipGatheringCreateForm(forms.Form):
    """Create a calendar entry whose invited Fellowship members already attend."""

    session_name = forms.CharField(label=_("Session name"), max_length=200)
    gathering_date = forms.DateField(widget=forms.HiddenInput())
    gathering_time = forms.TimeField(
        label=_("Time (optional)"),
        required=False,
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    members = forms.ModelMultipleChoiceField(
        label=_("Attending members"),
        queryset=FellowshipMembership.objects.none(),
        widget=forms.CheckboxSelectMultiple,
    )
    notify_participants = forms.BooleanField(label=_("Notify participants"), required=False)

    def __init__(self, *args, fellowship, **kwargs):
        super().__init__(*args, **kwargs)
        self.fellowship = fellowship
        self.fields["members"].queryset = fellowship.memberships.select_related("user").order_by(
            "user__name", "user__username"
        )


class SchedulingGatheringCreateForm(forms.ModelForm):
    class Meta:
        model = Gathering
        fields = ["gm_name", "session_name", "fellowship"]
        labels = {
            "gm_name": _("Your name"),
            "session_name": _("Session name"),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if user and user.is_authenticated:
            self.fields.pop("gm_name")
            self.fields["fellowship"].queryset = Fellowship.objects.filter(
                memberships__user=user,
                memberships__membership_type__in=[
                    FellowshipMembership.Type.ADMIN,
                    FellowshipMembership.Type.GM,
                ],
                closed_at__isnull=True,
            ).distinct()
            self.fields["fellowship"].empty_label = _("No Fellowship")
        else:
            self.fields["gm_name"].initial = _("Sir Unknown")
            self.fields.pop("fellowship")

    def save(self, commit=True):
        gathering = super().save(commit=False)
        if self.user and self.user.is_authenticated:
            gathering.gm_name = self.user.display_name
        gathering.minimum_players = 4
        gathering.game_system = "Custom RPG"
        gathering.status = Gathering.Status.SCHEDULING
        gathering.registration_deadline = None
        if commit:
            gathering.save()
        return gathering


class SchedulingDateSuggestionForm(forms.Form):
    date = forms.DateField(
        label=_("Date"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    time = forms.TimeField(
        label=_("Time"),
        required=False,
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )


SchedulingDateSuggestionFormSet = formset_factory(
    SchedulingDateSuggestionForm,
    extra=3,
    min_num=1,
    validate_min=True,
)


class GatheringAdminSettingsForm(forms.ModelForm):
    registration_deadline_day = forms.DateField(
        label=_("Registration deadline"),
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    registration_deadline_time = forms.TimeField(
        label=_("Time"),
        required=False,
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )

    class Meta:
        model = Gathering
        fields = [
            "gm_name",
            "gathering_day",
            "gathering_time",
            "minimum_players",
            "maximum_players",
            "image",
        ]
        labels = {
            "gm_name": _("Your name"),
        }
        widgets = {
            "gathering_day": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "gathering_time": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
            "image": forms.ClearableFileInput(attrs={"accept": "image/*"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if self.instance.registration_deadline:
            deadline = timezone.localtime(self.instance.registration_deadline)
            self.fields["registration_deadline_day"].initial = deadline.date()
            self.fields["registration_deadline_time"].initial = deadline.time().replace(microsecond=0)
        if not (user and user.is_authenticated):
            self.fields.pop("image")
        for field_name in ("gathering_time", "registration_deadline_time", "maximum_players", "image"):
            if field := self.fields.get(field_name):
                field.label = _("%(label)s (optional)") % {"label": field.label}

    def clean(self):
        cleaned = super().clean()
        gathering_day = cleaned.get("gathering_day")
        gathering_time = cleaned.get("gathering_time")
        deadline_day = cleaned.get("registration_deadline_day")
        deadline_time = cleaned.get("registration_deadline_time")
        if deadline_day:
            deadline = datetime.combine(deadline_day, deadline_time or time.min)
            if timezone.is_naive(deadline):
                deadline = timezone.make_aware(deadline, timezone.get_current_timezone())
        else:
            deadline = None
        cleaned["registration_deadline"] = deadline
        status = cleaned.get("status")
        if status is None:
            status = self.instance.status
        if status != Gathering.Status.SCHEDULING and not gathering_day:
            self.add_error("gathering_day", _("A gathering date is required outside scheduling mode."))
        if gathering_day and deadline:
            starts_at = datetime.combine(gathering_day, gathering_time or time.min)
            if timezone.is_naive(starts_at):
                starts_at = timezone.make_aware(starts_at, timezone.get_current_timezone())
        else:
            starts_at = None
        if starts_at and deadline and deadline >= starts_at:
            self.add_error("registration_deadline_day", _("The registration deadline must be before the gathering date."))
        if status == Gathering.Status.OPEN and not deadline:
            self.add_error("registration_deadline_day", _("A registration deadline is required for open fixed-date gatherings."))
        minimum_players = cleaned.get("minimum_players")
        maximum_players = cleaned.get("maximum_players")
        if minimum_players and maximum_players and maximum_players < minimum_players:
            self.add_error("maximum_players", _("Maximum players must be at least the minimum players."))
        return cleaned

    def save(self, commit=True):
        gathering = super().save(commit=False)
        gathering.registration_deadline = self.cleaned_data["registration_deadline"]
        if commit:
            gathering.save()
            self.save_m2m()
        return gathering


class GatheringAdminStatusForm(forms.ModelForm):
    class Meta:
        model = Gathering
        fields = ["status"]
        widgets = {
            "status": forms.RadioSelect,
        }

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        if status != Gathering.Status.SCHEDULING and not self.instance.gathering_day:
            self.add_error("status", _("A gathering date is required before selecting this status."))
        if status == Gathering.Status.OPEN and not self.instance.registration_deadline:
            self.add_error("status", _("A registration deadline is required before reopening a fixed-date gathering."))
        return cleaned


class GatheringAdminOptionalInfoForm(forms.ModelForm):
    class Meta:
        model = Gathering
        fields = [
            "game_system",
            "session_name",
            "location",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].label = _("%(label)s (optional)") % {
            "label": self.fields["location"].label
        }


class GatheringAdminDiscordForm(forms.ModelForm):
    class Meta:
        model = Gathering
        fields = [
            "discord_webhook",
            "post_to_discord",
            "discord_notify_participant_joined",
            "discord_notify_participant_left",
            "discord_notify_deadline",
            "discord_notify_gathering",
        ]
        labels = {
            "post_to_discord": _("Enabled"),
        }
        widgets = {
            "discord_webhook": forms.URLInput(attrs={"class": "form-control"}),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("post_to_discord") and not cleaned.get("discord_webhook"):
            self.add_error("discord_webhook", _("A Discord webhook URL is required when Discord notifications are enabled."))
        return cleaned


class ParticipationForm(forms.ModelForm):
    class SchedulingDateSuggestionChoiceField(forms.ModelMultipleChoiceField):
        def label_from_instance(self, obj):
            weekday = formats.date_format(obj.date, "l")
            date_label = formats.date_format(obj.date, "SHORT_DATE_FORMAT")
            date_label = f"{weekday}, {date_label}"
            if obj.time:
                return f"{date_label} {formats.time_format(obj.time, 'TIME_FORMAT')}"
            return date_label

    date_suggestions = forms.ModelMultipleChoiceField(
        label=_("Dates that work for you"),
        queryset=SchedulingDateSuggestion.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )

    class Meta:
        model = Participation
        fields = ["nickname", "email", "notifications_enabled"]
        labels = {
            "notifications_enabled": _("Notify me about changes"),
        }

    def __init__(self, *args, gathering=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.gathering = gathering
        if gathering and gathering.is_scheduling:
            self.fields["date_suggestions"] = self.SchedulingDateSuggestionChoiceField(
                label=_("Dates that work for you"),
                queryset=gathering.date_suggestions.all(),
                widget=forms.CheckboxSelectMultiple,
                required=False,
            )
        else:
            self.fields.pop("date_suggestions")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("notifications_enabled") and not cleaned.get("email"):
            self.add_error("email", _("Email is required when notifications are enabled."))
        if self.gathering and self.gathering.is_scheduling and not cleaned.get("date_suggestions"):
            self.add_error("date_suggestions", _("Select at least one date."))
        return cleaned


class SchedulingDateSelectionForm(forms.Form):
    class ChoiceField(forms.ModelMultipleChoiceField):
        def label_from_instance(self, obj):
            weekday = formats.date_format(obj.date, "l")
            date_label = formats.date_format(obj.date, "SHORT_DATE_FORMAT")
            date_label = f"{weekday}, {date_label}"
            if obj.time:
                return f"{date_label} {formats.time_format(obj.time, 'TIME_FORMAT')}"
            return date_label

    date_suggestions = ChoiceField(
        label=_("Dates that work for you"),
        queryset=SchedulingDateSuggestion.objects.none(),
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, gathering, participation=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date_suggestions"].queryset = gathering.date_suggestions.all()
        if participation and not self.is_bound:
            self.initial["date_suggestions"] = participation.date_selections.values_list("suggestion_id", flat=True)
