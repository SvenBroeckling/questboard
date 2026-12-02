from datetime import timedelta

from django import forms
from django.db.models import prefetch_related_objects
from django.forms import formset_factory
from django.utils import formats, timezone
from django.utils.translation import gettext_lazy as _

from fellowships.models import Fellowship, FellowshipMembership

from .models import Gathering, Participation, SchedulingDateSuggestion, combine_local


def anonymous_gm_name_field(form):
    """Leave the GM name of an anonymous gathering empty, so nobody publishes the model default."""
    form.initial["gm_name"] = ""
    form.fields["gm_name"].widget.attrs["placeholder"] = _("e.g. Mara")
    form.fields["gm_name"].help_text = _("Players see this name on the gathering page.")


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
            anonymous_gm_name_field(self)
            self.fields.pop("fellowship")

    def save(self, commit=True):
        gathering = super().save(commit=False)
        if self.user and self.user.is_authenticated:
            gathering.gm_name = self.user.display_name
        gathering.gathering_day = self.cleaned_data["gathering_date_day"]
        gathering.gathering_time = self.cleaned_data.get("gathering_time")
        gathering.registration_deadline = gathering.starts_at - timedelta(days=3)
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
    post_to_discord = forms.BooleanField(
        label=_("Post the poll to the Fellowship's Discord channel"),
        help_text=_("Only Fellowships with a Discord channel get the post."),
        required=False,
        initial=True,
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
            if not self.fields["fellowship"].queryset.exclude(discord_webhook="").exists():
                self.fields.pop("post_to_discord")
        else:
            anonymous_gm_name_field(self)
            self.fields.pop("fellowship")
            self.fields.pop("post_to_discord")

    def save(self, commit=True):
        gathering = super().save(commit=False)
        if self.user and self.user.is_authenticated:
            gathering.gm_name = self.user.display_name
        # Posts go to the Fellowship webhook, resolved at send time; the gathering keeps no copy.
        gathering.post_to_discord = bool(
            self.cleaned_data.get("post_to_discord") and gathering.fellowship and gathering.fellowship.discord_webhook
        )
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
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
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
            deadline = combine_local(deadline_day, deadline_time)
        else:
            deadline = None
        cleaned["registration_deadline"] = deadline
        status = self.instance.status
        if status != Gathering.Status.SCHEDULING and not gathering_day:
            self.add_error("gathering_day", _("A gathering date is required outside scheduling mode."))
        if gathering_day and deadline:
            starts_at = combine_local(gathering_day, gathering_time)
        else:
            starts_at = None
        if starts_at and deadline and deadline >= starts_at:
            self.add_error(
                "registration_deadline_day", _("The registration deadline must be before the gathering date.")
            )
        if status == Gathering.Status.OPEN and not deadline:
            self.add_error(
                "registration_deadline_day", _("A registration deadline is required for open fixed-date gatherings.")
            )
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
        self.fields["location"].label = _("%(label)s (optional)") % {"label": self.fields["location"].label}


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
        fellowship_webhook = self.instance.fellowship.discord_webhook if self.instance.fellowship_id else ""
        if cleaned.get("post_to_discord") and not cleaned.get("discord_webhook") and not fellowship_webhook:
            self.add_error(
                "discord_webhook", _("A Discord webhook URL is required when Discord notifications are enabled.")
            )
        return cleaned


class DateSuggestionVoteWidget(forms.CheckboxSelectMultiple):
    """Checkboxes whose options also carry the votes so far, for includes/vote_row.html.

    ``participation`` is the voter who fills in the form (None for a new participant). Their
    stored votes are replaced by the current checkbox state, so the count stays right when the
    page is shown again after a validation error. Each option gets:

    - ``suggestion``: the SchedulingDateSuggestion,
    - ``vote_count`` and ``voters``: yes votes and nicknames, the viewer's current choice included,
    - ``leading``: most votes (ties included),
    - ``voter_total``: people with at least one stored vote (bar scale for read-only rows),
    - ``ballot_total``: the other voters plus the viewer (bar scale for toggle rows),
    - ``is_free`` and its ``note``: the date is in ``free_dates``, the viewer's free days from the
      Fellowship calendar.
    """

    participation = None
    free_dates = frozenset()

    def optgroups(self, name, value, attrs=None):
        groups = super().optgroups(name, value, attrs)
        options = [option for _group, group_options, _index in groups for option in group_options]
        suggestions = [option["value"].instance for option in options]
        prefetch_related_objects(suggestions, "selections__participation")
        viewer_id = self.participation.pk if self.participation else None
        voter_ids = set()
        other_voter_ids = set()
        for option, suggestion in zip(options, suggestions, strict=True):
            selections = list(suggestion.selections.all())
            voter_ids.update(selection.participation_id for selection in selections)
            others = [selection for selection in selections if selection.participation_id != viewer_id]
            other_voter_ids.update(selection.participation_id for selection in others)
            voters = [selection.participation.nickname for selection in others]
            if option["selected"] and self.participation:
                voters.append(self.participation.nickname)
            option["suggestion"] = suggestion
            option["is_free"] = suggestion.date in self.free_dates
            option["note"] = _("Free in your calendar") if option["is_free"] else ""
            option["voters"] = voters
            option["vote_count"] = len(others) + (1 if option["selected"] else 0)
        top_count = max((option["vote_count"] for option in options), default=0)
        for option in options:
            option["leading"] = top_count > 0 and option["vote_count"] == top_count
            option["voter_total"] = len(voter_ids)
            option["ballot_total"] = len(other_voter_ids) + 1
        return groups


class DateSuggestionChoiceField(forms.ModelMultipleChoiceField):
    """Labels a date suggestion as "Weekday, date" with an optional time."""

    def label_from_instance(self, obj):
        weekday = formats.date_format(obj.date, "l")
        date_label = f"{weekday}, {formats.date_format(obj.date, 'SHORT_DATE_FORMAT')}"
        if obj.time:
            return f"{date_label} {formats.time_format(obj.time, 'TIME_FORMAT')}"
        return date_label


class ParticipationForm(forms.ModelForm):
    date_suggestions = DateSuggestionChoiceField(
        label=_("Dates that work for you"),
        queryset=SchedulingDateSuggestion.objects.none(),
        widget=DateSuggestionVoteWidget,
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
            self.fields["date_suggestions"].queryset = gathering.date_suggestions.all()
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
    date_suggestions = DateSuggestionChoiceField(
        label=_("Dates that work for you"),
        queryset=SchedulingDateSuggestion.objects.none(),
        widget=DateSuggestionVoteWidget,
    )

    def __init__(self, *args, gathering, participation=None, free_dates=frozenset(), allow_empty=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date_suggestions"].queryset = gathering.date_suggestions.all()
        self.fields["date_suggestions"].widget.participation = participation
        self.fields["date_suggestions"].widget.free_dates = frozenset(free_dates)
        # The one-tap list of Fellowship polls saves every change, including taking back the last date.
        self.fields["date_suggestions"].required = not allow_empty
        if participation and not self.is_bound:
            self.initial["date_suggestions"] = participation.date_selections.values_list("suggestion_id", flat=True)
