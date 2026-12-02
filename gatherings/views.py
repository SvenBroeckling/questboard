from datetime import date
from urllib.parse import urlencode

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, UpdateView, View

from fellowships.models import (
    FellowshipAccessRequest,
    FellowshipActivity,
    FellowshipAvailability,
    FellowshipMembership,
)

from .forms import (
    GatheringAdminDiscordForm,
    GatheringAdminOptionalInfoForm,
    GatheringAdminSettingsForm,
    GatheringAdminStatusForm,
    GatheringCreateForm,
    ParticipationForm,
    SchedulingDateSelectionForm,
    SchedulingDateSuggestionFormSet,
    SchedulingGatheringCreateForm,
)
from .models import Gathering, NotificationEvent, Participation, SchedulingDateSelection
from .services import build_gathering_ical, discord_webhook_for, notification_service

MANAGING_MEMBERSHIP_TYPES = (FellowshipMembership.Type.ADMIN, FellowshipMembership.Type.GM)
# A link from the fellowship calendar prefills the poll; more dates than this are ignored.
MAX_PREFILLED_DATES = 20


def current_participation(request, gathering):
    """The participation of this visitor: by account, or by browser session for anonymous visitors."""
    filters = Q()
    if request.user.is_authenticated:
        filters |= Q(user=request.user)
    if request.session.session_key:
        filters |= Q(session_key=request.session.session_key)
    if not filters:
        return None
    return gathering.participations.filter(filters).first()


def fellowship_membership_for(gathering, user):
    if not gathering.fellowship_id or not user.is_authenticated:
        return None
    return FellowshipMembership.objects.filter(fellowship_id=gathering.fellowship_id, user=user).first()


def is_fellowship_poll(gathering):
    return bool(gathering.fellowship_id) and gathering.is_scheduling


def poll_voting_error(gathering, membership):
    """Why this visitor may not vote on the poll right now, or ``None``.

    Fellowship polls take votes from members only (anyone else gets join / access request / register
    offers on the poll page instead); other polls stay open to everyone holding the link.
    """
    if not gathering.is_scheduling:
        return _("This poll no longer takes votes.")
    if gathering.fellowship_id and not membership:
        return _("Only members of %(fellowship)s can vote on this poll.") % {"fellowship": gathering.fellowship.name}
    return None


def member_free_dates(gathering, membership):
    """Suggested dates this member marked free in the Fellowship calendar."""
    if not membership:
        return set()
    return set(
        FellowshipAvailability.objects.filter(
            fellowship_id=gathering.fellowship_id,
            user_id=membership.user_id,
            date__in=gathering.date_suggestions.values("date"),
        ).values_list("date", flat=True)
    )


def poll_vote_context(gathering, participation, membership, data=None):
    """The one-tap vote list of a Fellowship poll (``gatherings/partials/poll_votes.html``).

    Free days from the Fellowship calendar are highlighted and offered through "vote for my free
    days", never voted for silently.
    """
    free_dates = member_free_dates(gathering, membership)
    selected_dates = (
        set(participation.date_selections.values_list("suggestion__date", flat=True)) if participation else set()
    )
    can_vote = poll_voting_error(gathering, membership) is None
    return {
        "vote_form": SchedulingDateSelectionForm(
            data, gathering=gathering, participation=participation, free_dates=free_dates, allow_empty=True
        ),
        "poll_closed": not can_vote,
        "can_vote_free_days": can_vote and bool(free_dates - selected_dates),
        "missing_members": fellowship_missing_members(gathering) if gathering.fellowship_id else [],
    }


def fellowship_missing_members(gathering):
    """Fellowship members who have not answered the poll yet."""
    answered_user_ids = gathering.participations.filter(user__isnull=False).values("user_id")
    return [
        membership.user
        for membership in gathering.fellowship.memberships.select_related("user")
        .exclude(user_id__in=answered_user_ids)
        .order_by("user__name", "user__username")
    ]


def fellowship_poll_access(request, gathering, membership):
    """What the poll page offers a visitor of a Fellowship poll.

    Members see who has not answered yet. Everyone else gets the way in that applies to them:
    joining through the poll link (when the Fellowship admits members that way), an access request
    for a private Fellowship, or log in / register for anonymous visitors. Every URL leads back to
    the poll.
    """
    fellowship = gathering.fellowship
    poll_url = gathering.public_url()
    next_query = urlencode({"next": poll_url})
    access = {"fellowship": fellowship, "membership": membership, "is_member": membership is not None}
    if membership:
        return access
    can_join = fellowship.poll_links_admit_members and not fellowship.is_closed
    access["join_url"] = reverse("fellowships:join", kwargs={"slug": fellowship.slug}) if can_join else ""
    access["join_gathering"] = gathering.public_hash if can_join else ""
    if request.user.is_authenticated:
        access_request = None
        if not can_join and not fellowship.is_public and not fellowship.is_closed:
            access_request = FellowshipAccessRequest.objects.filter(fellowship=fellowship, user=request.user).first()
            if not access_request:
                request_url = reverse("fellowships:request_access", kwargs={"slug": fellowship.slug})
                access["access_request_url"] = f"{request_url}?{next_query}"
        access["access_request"] = access_request
    else:
        access["login_url"] = f"{reverse('login')}?{next_query}"
        access["register_url"] = f"{reverse('django_registration_register')}?{next_query}"
    return access


def prefilled_dates(values):
    """Valid ISO dates from ``?date=`` parameters, in order and without duplicates."""
    dates = []
    for value in values[:MAX_PREFILLED_DATES]:
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            continue
        if parsed not in dates:
            dates.append(parsed)
    return dates


class GatheringCreateView(FormView):
    form_class = GatheringCreateForm
    template_name = "gatherings/gathering_form.html"

    def get_initial(self):
        initial = super().get_initial()
        if fellowship_id := self.request.GET.get("fellowship"):
            initial["fellowship"] = fellowship_id
        if gathering_date := self.request.GET.get("date"):
            initial["gathering_date_day"] = gathering_date
        return initial

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        gathering = form.save(commit=False)
        if self.request.user.is_authenticated:
            gathering.creator = self.request.user
        gathering.save()
        if gathering.fellowship_id:
            gathering.fellowship.record_activity(
                FellowshipActivity.Event.GATHERING_CREATED,
                actor=self.request.user,
                gathering=gathering,
            )
        notification_service.notify_admins_gathering_created(gathering, self.request)
        if not self.request.user.is_authenticated:
            Gathering.remember_in_session(self.request, gathering)
        if gathering.post_to_discord:
            notification_service.announce_public_link(gathering, self.request)
        return redirect("gatherings:admin", admin_hash=gathering.admin_hash)


class SchedulingGatheringCreateView(FormView):
    form_class = SchedulingGatheringCreateForm
    template_name = "gatherings/scheduling_form.html"

    def get_initial(self):
        initial = super().get_initial()
        if fellowship_id := self.request.GET.get("fellowship"):
            initial["fellowship"] = fellowship_id
        return initial

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_suggestion_formset(self):
        if self.request.method == "POST":
            return SchedulingDateSuggestionFormSet(self.request.POST, prefix="suggestions")
        initial = [{"date": day} for day in prefilled_dates(self.request.GET.getlist("date"))]
        return SchedulingDateSuggestionFormSet(prefix="suggestions", initial=initial)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("suggestion_formset", self.get_suggestion_formset())
        return context

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        suggestion_formset = self.get_suggestion_formset()
        if form.is_valid() and suggestion_formset.is_valid():
            return self.form_valid(form, suggestion_formset)
        return self.form_invalid(form, suggestion_formset)

    def form_invalid(self, form, suggestion_formset=None):
        return self.render_to_response(
            self.get_context_data(form=form, suggestion_formset=suggestion_formset or self.get_suggestion_formset())
        )

    def form_valid(self, form, suggestion_formset):
        with transaction.atomic():
            gathering = form.save(commit=False)
            if self.request.user.is_authenticated:
                gathering.creator = self.request.user
            gathering.save()
            if gathering.fellowship_id:
                gathering.fellowship.record_activity(
                    FellowshipActivity.Event.GATHERING_CREATED,
                    actor=self.request.user,
                    gathering=gathering,
                )
            notification_service.notify_admins_gathering_created(gathering, self.request)
            for suggestion_form in suggestion_formset:
                if not suggestion_form.cleaned_data:
                    continue
                gathering.date_suggestions.create(
                    date=suggestion_form.cleaned_data["date"],
                    time=suggestion_form.cleaned_data.get("time"),
                )
        if not self.request.user.is_authenticated:
            Gathering.remember_in_session(self.request, gathering)
        if gathering.post_to_discord:
            notification_service.announce_public_link(gathering, self.request)
        if gathering.fellowship_id:
            notification_service.notify_fellowship_poll_created(gathering, self.request)
        return redirect("gatherings:admin", admin_hash=gathering.admin_hash)


class GatheringAdminView(UpdateView):
    model = Gathering
    form_class = GatheringAdminSettingsForm
    slug_field = "admin_hash"
    slug_url_kwarg = "admin_hash"
    template_name = "gatherings/gathering_admin.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        if self.request.method in {"POST", "PUT"} and self.request.POST.get("action"):
            kwargs.pop("data", None)
            kwargs.pop("files", None)
        kwargs["user"] = self.request.user
        return kwargs

    def get_optional_info_form(self):
        kwargs = {"instance": self.object}
        if self.request.method == "POST" and self.request.POST.get("action") == "save_optional_info":
            kwargs["data"] = self.request.POST
        return GatheringAdminOptionalInfoForm(**kwargs)

    def get_status_form(self):
        kwargs = {"instance": self.object}
        if self.request.method == "POST" and self.request.POST.get("action") == "save_status":
            kwargs["data"] = self.request.POST
        return GatheringAdminStatusForm(**kwargs)

    def get_discord_form(self):
        kwargs = {"instance": self.object}
        if self.request.method == "POST" and self.request.POST.get("action") in {
            "save_discord_settings",
            "announce_discord",
        }:
            kwargs["data"] = self.request.POST
        return GatheringAdminDiscordForm(**kwargs)

    def get_suggestion_formset(self):
        kwargs = {"prefix": "admin_suggestions"}
        if self.request.method == "POST" and self.request.POST.get("action") == "add_date_suggestions":
            kwargs["data"] = self.request.POST
        return SchedulingDateSuggestionFormSet(**kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("optional_info_form", self.get_optional_info_form())
        context.setdefault("status_form", self.get_status_form())
        context.setdefault("discord_form", self.get_discord_form())
        context.setdefault("suggestion_formset", self.get_suggestion_formset())
        context["public_link"] = self.object.full_public_url(self.request)
        context["admin_link"] = self.object.full_admin_url(self.request)
        context["can_upload_image"] = self.request.user.is_authenticated
        context["date_suggestions"] = self.object.date_suggestions.prefetch_related("selections__participation")
        # People who ticked at least one date; a participation without votes has not voted.
        context["poll_voter_count"] = (
            self.object.participations.filter(date_selections__isnull=False).distinct().count()
        )
        if is_fellowship_poll(self.object):
            context["missing_members"] = fellowship_missing_members(self.object)
        status_descriptions = {
            Gathering.Status.SCHEDULING: _("Players vote on possible dates. No fixed gathering date is required yet."),
            Gathering.Status.OPEN: _(
                "The gathering has a fixed date and accepts participants until the registration deadline."
            ),
            Gathering.Status.CONFIRMED: _("The gathering is happening on the selected date."),
            Gathering.Status.CANCELLED: _("The gathering is cancelled and no longer accepts participants."),
        }
        context["status_choices"] = [
            {
                "value": value,
                "label": label,
                "description": status_descriptions[value],
                "checked": self.object.status == value,
            }
            for value, label in Gathering.Status.choices
        ]
        return context

    def get_success_url(self):
        return reverse("gatherings:admin", kwargs={"admin_hash": self.object.admin_hash})

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        if request.POST.get("action") == "delete":
            if request.POST.get("confirmation") != "delete":
                messages.error(request, _("Please confirm that you want to permanently delete this gathering."))
                return redirect(self.get_success_url())
            gathering_id = self.object.pk
            self.object.delete()
            request.session["claimable_gathering_ids"] = [
                pk for pk in request.session.get("claimable_gathering_ids", []) if pk != gathering_id
            ]
            request.session.modified = True
            messages.success(request, _("Gathering deleted."))
            return redirect("base:landing")
        if request.POST.get("action") == "confirm_suggestion":
            suggestion = get_object_or_404(
                self.object.date_suggestions,
                pk=request.POST.get("suggestion_id"),
            )
            with transaction.atomic():
                # Claim the poll: of two managers confirming at once, only one gets here, so the other
                # cannot prune the voters of the date that wins.
                claimed = Gathering.objects.filter(pk=self.object.pk, status=Gathering.Status.SCHEDULING).update(
                    gathering_day=suggestion.date,
                    gathering_time=suggestion.time,
                    status=Gathering.Status.CONFIRMED,
                    updated_at=timezone.now(),
                )
                if not claimed:
                    messages.error(request, _("This gathering is no longer in scheduling mode."))
                    return redirect(self.get_success_url())
                # Only those who can make the picked date stay in the party, so the confirmation and its
                # calendar invitation reach exactly them.
                self.object.participations.exclude(date_selections__suggestion=suggestion).delete()
            self.object.refresh_from_db()
            notification_service.notify(self.object, NotificationEvent.Event.CONFIRMED, request=request)
            messages.success(request, _("Gathering confirmed."))
            return redirect(self.get_success_url())
        if request.POST.get("action") == "remove_suggestion":
            if not self.object.is_scheduling:
                messages.error(request, _("Date suggestions can only be removed while scheduling is active."))
                return redirect(self.get_success_url())
            suggestion = get_object_or_404(
                self.object.date_suggestions,
                pk=request.POST.get("suggestion_id"),
            )
            suggestion.delete()
            messages.success(request, _("Date suggestion removed."))
            return redirect(self.get_success_url())
        if request.POST.get("action") == "add_date_suggestions":
            suggestion_formset = self.get_suggestion_formset()
            if not self.object.is_scheduling:
                messages.error(request, _("Date suggestions can only be added while scheduling is active."))
                return redirect(self.get_success_url())
            if not suggestion_formset.is_valid():
                return self.render_to_response(self.get_context_data(suggestion_formset=suggestion_formset))
            created_count = 0
            for suggestion_form in suggestion_formset:
                if not suggestion_form.cleaned_data:
                    continue
                created = self.object.date_suggestions.get_or_create(
                    date=suggestion_form.cleaned_data["date"],
                    time=suggestion_form.cleaned_data.get("time"),
                )[1]
                if created:
                    created_count += 1
            if created_count:
                messages.success(request, _("Date suggestions added."))
            else:
                messages.info(request, _("No new date suggestions were added."))
            return redirect(self.get_success_url())
        if request.POST.get("action") == "save_status":
            status_form = self.get_status_form()
            previous_status = self.object.status
            if self.object.is_scheduling and request.POST.get("status") != Gathering.Status.SCHEDULING:
                messages.error(
                    request,
                    _("Confirm that you want to remove the date poll before leaving scheduling mode."),
                )
                return redirect(self.get_success_url())
            if not status_form.is_valid():
                for error in status_form.errors.get("status", []):
                    messages.error(request, error)
                return redirect(self.get_success_url())
            self.object = status_form.save()
            notified = False
            if self.object.status != previous_status and self.object.is_fixed_date:
                notification_event = {
                    Gathering.Status.CONFIRMED: NotificationEvent.Event.CONFIRMED,
                    Gathering.Status.CANCELLED: NotificationEvent.Event.CANCELLED,
                }.get(self.object.status)
                if notification_event:
                    notified = notification_service.notify(self.object, notification_event, request=request)
            if not notified and self.object.fellowship_id and self.object.status != previous_status:
                event = {
                    Gathering.Status.CONFIRMED: FellowshipActivity.Event.GATHERING_CONFIRMED,
                    Gathering.Status.CANCELLED: FellowshipActivity.Event.GATHERING_CANCELLED,
                }.get(self.object.status)
                if event:
                    self.object.fellowship.record_activity(
                        event,
                        actor=request.user if request.user.is_authenticated else None,
                        gathering=self.object,
                    )
            messages.success(request, _("Gathering status saved."))
            return redirect(self.get_success_url())
        if request.POST.get("action") == "discard_scheduling":
            if not self.object.is_scheduling:
                messages.error(request, _("This gathering is no longer in scheduling mode."))
                return redirect(self.get_success_url())
            with transaction.atomic():
                self.object.discard_scheduling_dates()
                self.object.status = Gathering.Status.OPEN
                self.object.save(update_fields=["status", "updated_at"])
            messages.success(request, _("Date poll removed. The gathering is now open."))
            return redirect(self.get_success_url())
        if request.POST.get("action") == "save_optional_info":
            optional_info_form = self.get_optional_info_form()
            if not optional_info_form.is_valid():
                return self.render_to_response(self.get_context_data(optional_info_form=optional_info_form))
            self.object = optional_info_form.save()
            messages.success(request, _("Gathering information saved."))
            return redirect(self.get_success_url())
        if request.POST.get("action") == "save_discord_settings":
            discord_form = self.get_discord_form()
            if not discord_form.is_valid():
                return self.render_to_response(self.get_context_data(discord_form=discord_form))
            self.object = discord_form.save()
            messages.success(request, _("Discord notification settings saved."))
            return redirect(self.get_success_url())
        if request.POST.get("action") == "announce_discord":
            discord_form = self.get_discord_form()
            if not discord_form.is_valid():
                return self.render_to_response(self.get_context_data(discord_form=discord_form))
            self.object = discord_form.save()
            if not self.object.post_to_discord or not discord_webhook_for(self.object):
                messages.error(request, _("Enable Discord notifications and add a webhook before announcing."))
            else:
                notification_service.announce_public_link(self.object, request)
                messages.success(request, _("Gathering announced on Discord."))
            return redirect(self.get_success_url())
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        image_uploaded = "image" in self.request.FILES
        gathering = form.save()
        if image_uploaded:
            notification_service.notify_admins_image_uploaded(gathering, self.request)
        messages.success(self.request, _("Gathering settings saved."))
        return redirect(self.get_success_url())


class GatheringCalendarView(View):
    def get(self, request, public_hash, *args, **kwargs):
        gathering = get_object_or_404(Gathering, public_hash=public_hash)
        if not gathering.is_fixed_date or gathering.status == Gathering.Status.CANCELLED:
            raise Http404

        ical = build_gathering_ical(gathering, request.build_absolute_uri(gathering.public_url()))
        response = HttpResponse(ical, content_type="text/calendar; charset=utf-8")
        filename = slugify(gathering.session_name) or "questboard"
        response["Content-Disposition"] = f'attachment; filename="{filename}.ics"'
        return response


class ParticipateView(FormView):
    form_class = ParticipationForm
    template_name = "gatherings/participate.html"

    def dispatch(self, request, *args, **kwargs):
        self.gathering = get_object_or_404(
            Gathering.objects.select_related("fellowship"), public_hash=kwargs["public_hash"]
        )
        self.membership = fellowship_membership_for(self.gathering, request.user)
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["gathering"] = self.gathering
        if self.request.method == "GET" and self.request.user.is_authenticated:
            kwargs.setdefault("initial", {})["nickname"] = self.request.user.display_name
        return kwargs

    def get_current_participation(self):
        return current_participation(self.request, self.gathering)

    def get_social_description(self):
        if self.gathering.is_scheduling:
            description = _("Date poll for %(session_name)s, a %(game_system)s gathering by %(gm_name)s.") % {
                "session_name": self.gathering.session_name,
                "game_system": self.gathering.game_system,
                "gm_name": self.gathering.gm_name,
            }
        elif self.gathering.starts_at:
            starts_at = timezone.localtime(self.gathering.starts_at)
            if self.gathering.gathering_time:
                starts_at_display = date_format(starts_at, "SHORT_DATETIME_FORMAT")
            else:
                starts_at_display = date_format(starts_at, "SHORT_DATE_FORMAT")
            description = _("Join %(session_name)s, a %(game_system)s gathering by %(gm_name)s on %(starts_at)s.") % {
                "session_name": self.gathering.session_name,
                "game_system": self.gathering.game_system,
                "gm_name": self.gathering.gm_name,
                "starts_at": starts_at_display,
            }
        else:
            description = _("Join %(session_name)s, a %(game_system)s gathering by %(gm_name)s.") % {
                "session_name": self.gathering.session_name,
                "game_system": self.gathering.game_system,
                "gm_name": self.gathering.gm_name,
            }
        if self.gathering.location:
            description = _("%(description)s Location: %(location)s") % {
                "description": description,
                "location": self.gathering.location,
            }
        return description

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["gathering"] = self.gathering
        context["can_edit_gathering"] = (
            self.request.user.is_authenticated and self.gathering.creator_id == self.request.user.pk
        ) or (self.membership is not None and self.membership.membership_type in MANAGING_MEMBERSHIP_TYPES)
        context["participations"] = self.gathering.participations.all()
        context["current_participation"] = self.get_current_participation()
        if is_fellowship_poll(self.gathering) and self.membership:
            context.update(poll_vote_context(self.gathering, context["current_participation"], self.membership))
        if is_fellowship_poll(self.gathering):
            context["fellowship_poll"] = fellowship_poll_access(self.request, self.gathering, self.membership)
        if self.gathering.is_scheduling and context["current_participation"]:
            context.setdefault("selection_form", self.get_selection_form(context["current_participation"]))
        context["is_full"] = self.gathering.has_reached_maximum
        context["social_description"] = self.get_social_description()
        if self.gathering.image:
            context["social_image_url"] = self.request.build_absolute_uri(self.gathering.image.url)
        return context

    def get_selection_form(self, participation, data=None):
        return SchedulingDateSelectionForm(
            data,
            gathering=self.gathering,
            participation=participation,
        )

    def post(self, request, *args, **kwargs):
        if request.POST.get("action") == "remove":
            participation = self.get_current_participation()
            if participation:
                nickname = participation.nickname
                participation.delete()
                participation.nickname = nickname
                notification_service.notify(
                    self.gathering,
                    NotificationEvent.Event.PARTICIPANT_LEFT,
                    request=request,
                    participation=participation,
                )
                messages.success(request, _("You left the gathering."))
            return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
        if request.POST.get("action") == "update_dates":
            participation = self.get_current_participation()
            if not participation or not self.gathering.is_scheduling:
                return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
            if error := poll_voting_error(self.gathering, self.membership):
                messages.error(request, error)
                return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
            selection_form = self.get_selection_form(participation, request.POST)
            if selection_form.is_valid():
                selected_suggestion_ids = set(
                    selection_form.cleaned_data["date_suggestions"].values_list("pk", flat=True)
                )
                existing_suggestion_ids = set(participation.date_selections.values_list("suggestion_id", flat=True))
                with transaction.atomic():
                    participation.date_selections.exclude(suggestion_id__in=selected_suggestion_ids).delete()
                    SchedulingDateSelection.objects.bulk_create(
                        [
                            SchedulingDateSelection(participation=participation, suggestion_id=suggestion_id)
                            for suggestion_id in selected_suggestion_ids - existing_suggestion_ids
                        ]
                    )
                messages.success(request, _("Your date selection was updated."))
                return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
            return self.render_to_response(self.get_context_data(form=self.get_form(), selection_form=selection_form))
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        if self.gathering.status not in [Gathering.Status.OPEN, Gathering.Status.SCHEDULING]:
            form.add_error(None, _("This gathering is no longer open for participation."))
            return self.form_invalid(form)
        if is_fellowship_poll(self.gathering) and (error := poll_voting_error(self.gathering, self.membership)):
            form.add_error(None, error)
            return self.form_invalid(form)
        if self.get_current_participation():
            messages.info(self.request, _("You are already signed up for this gathering."))
            return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
        if self.gathering.has_reached_maximum:
            form.add_error(None, _("This gathering is full."))
            return self.form_invalid(form)
        if not self.request.session.session_key:
            self.request.session.create()
        participation = form.save(commit=False)
        participation.gathering = self.gathering
        participation.session_key = self.request.session.session_key
        if self.request.user.is_authenticated:
            participation.user = self.request.user
        try:
            with transaction.atomic():
                participation.save()
                if self.gathering.is_scheduling:
                    SchedulingDateSelection.objects.bulk_create(
                        [
                            SchedulingDateSelection(participation=participation, suggestion=suggestion)
                            for suggestion in form.cleaned_data["date_suggestions"]
                        ]
                    )
        except IntegrityError:
            form.add_error(None, _("You or this nickname are already signed up for this gathering."))
            return self.form_invalid(form)
        notification_service.notify(
            self.gathering,
            NotificationEvent.Event.PARTICIPANT_JOINED,
            request=self.request,
            participation=participation,
        )
        messages.success(self.request, _("You joined the gathering."))
        return redirect("gatherings:participate", public_hash=self.gathering.public_hash)


class PollVoteView(View):
    """Base for the one-tap poll endpoints. They answer HTMX with the vote list partial."""

    http_method_names = ["post"]

    def dispatch(self, request, *args, **kwargs):
        self.gathering = get_object_or_404(
            Gathering.objects.select_related("fellowship"), public_hash=kwargs["public_hash"]
        )
        self.membership = fellowship_membership_for(self.gathering, request.user)
        self.participation = current_participation(request, self.gathering)
        return super().dispatch(request, *args, **kwargs)

    def voting_error(self):
        if error := poll_voting_error(self.gathering, self.membership):
            return error
        if not self.participation and not self.request.user.is_authenticated:
            return _("Enter a nickname to vote.")
        return None

    def participation_for_vote(self):
        """The visitor's participation, created from their account on the first vote.

        Returns ``(participation, created)``; ``participation`` is ``None`` when the gathering is full.
        """
        if self.participation:
            return self.participation, False
        if self.gathering.has_reached_maximum:
            return None, False
        user = self.request.user
        taken = set(self.gathering.participations.values_list("nickname", flat=True))
        candidates = [user.display_name, user.get_username(), f"{user.display_name} ({user.get_username()})"]
        nickname = next((candidate for candidate in candidates if candidate not in taken), candidates[-1])
        try:
            with transaction.atomic():
                participation = Participation.objects.create(
                    gathering=self.gathering,
                    user=user,
                    nickname=nickname,
                    email=user.email,
                    notifications_enabled=user.notify_by_email and bool(user.email),
                )
        except IntegrityError:
            # A parallel request (another tap, "vote for my free days") created it first.
            self.participation = self.gathering.participations.filter(user=user).first()
            return self.participation, False
        self.participation = participation
        return participation, True

    def announce_new_participant(self, participation):
        notification_service.notify(
            self.gathering,
            NotificationEvent.Event.PARTICIPANT_JOINED,
            request=self.request,
            participation=participation,
        )

    def respond(self, error=None, saved=False):
        if not self.request.htmx:
            if error:
                messages.error(self.request, error)
            elif saved:
                messages.success(self.request, _("Your date selection was updated."))
            return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
        context = {
            "gathering": self.gathering,
            "poll_error": error,
            "poll_saved": saved,
            **poll_vote_context(self.gathering, self.participation, self.membership),
        }
        response = render(self.request, "gatherings/partials/poll_votes.html", context)
        if error:
            # Nothing was stored; questboard.js takes back the tick it already showed.
            response["HX-Trigger"] = "qb:vote-refused"
        return response


class PollVoteSaveView(PollVoteView):
    """Store the visitor's yes votes.

    A tap (HTMX) sends ``suggestion`` and sets just that date to the state of its checkbox, so a
    request that was already on its way cannot undo another date. "Select all dates" sends
    ``all_dates`` (1 or 0) and sets every date of the poll, or none, in one request. Without
    JavaScript the form posts the whole list and the votes become exactly the ticked dates.
    """

    def post(self, request, *args, **kwargs):
        if error := self.voting_error():
            return self.respond(error)
        if "suggestion" in request.POST:
            return self.set_one(request.POST["suggestion"], request.POST.getlist("date_suggestions"))
        if "all_dates" in request.POST:
            selected_ids = set()
            if request.POST["all_dates"] == "1":
                selected_ids = set(self.gathering.date_suggestions.values_list("pk", flat=True))
            return self.replace_votes(selected_ids)
        form = SchedulingDateSelectionForm(
            request.POST, gathering=self.gathering, participation=self.participation, allow_empty=True
        )
        if not form.is_valid():
            return self.respond(_("Those dates are no longer part of this poll. Reload the page."))
        return self.replace_votes(set(form.cleaned_data["date_suggestions"].values_list("pk", flat=True)))

    def replace_votes(self, selected_ids):
        if not selected_ids and not self.participation:
            return self.respond()
        participation, created = self.participation_for_vote()
        if not participation:
            return self.respond(_("This gathering is full."))
        with transaction.atomic():
            participation.date_selections.exclude(suggestion_id__in=selected_ids).delete()
            SchedulingDateSelection.objects.bulk_create(
                [
                    SchedulingDateSelection(participation=participation, suggestion_id=suggestion_id)
                    for suggestion_id in selected_ids
                ],
                ignore_conflicts=True,
            )
        if created:
            self.announce_new_participant(participation)
        return self.respond(saved=True)

    def set_one(self, suggestion_id, ticked_ids):
        suggestion = self.gathering.date_suggestions.filter(
            pk=suggestion_id if suggestion_id.isdigit() else None
        ).first()
        if not suggestion:
            return self.respond(_("Those dates are no longer part of this poll. Reload the page."))
        if str(suggestion.pk) not in ticked_ids:
            if self.participation:
                self.participation.date_selections.filter(suggestion=suggestion).delete()
            return self.respond(saved=True)
        participation, created = self.participation_for_vote()
        if not participation:
            return self.respond(_("This gathering is full."))
        SchedulingDateSelection.objects.get_or_create(participation=participation, suggestion=suggestion)
        if created:
            self.announce_new_participant(participation)
        return self.respond(saved=True)


class PollVoteFreeDaysView(PollVoteView):
    """Vote yes for every suggested date the member marked free in the Fellowship calendar."""

    def post(self, request, *args, **kwargs):
        if error := self.voting_error():
            return self.respond(error)
        if not self.membership:
            return self.respond(_("Only Fellowship polls know your free days."))
        free_suggestions = list(
            self.gathering.date_suggestions.filter(
                date__in=FellowshipAvailability.objects.filter(
                    fellowship_id=self.gathering.fellowship_id, user=request.user
                ).values("date")
            )
        )
        if not free_suggestions:
            return self.respond(_("None of the suggested dates is marked free in your calendar."))
        participation, created = self.participation_for_vote()
        if not participation:
            return self.respond(_("This gathering is full."))
        SchedulingDateSelection.objects.bulk_create(
            [
                SchedulingDateSelection(participation=participation, suggestion=suggestion)
                for suggestion in free_suggestions
            ],
            ignore_conflicts=True,
        )
        if created:
            self.announce_new_participant(participation)
        return self.respond(saved=True)
