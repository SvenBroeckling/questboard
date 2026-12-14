from datetime import date
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView, FormView, View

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


def other_poll_dates(gathering):
    """The dates of a finished date poll besides the one that was confirmed.

    Confirming a date keeps the poll's suggestions (GatheringManagement.do_confirm_suggestion), so
    the page can still say which other dates were up for vote. Empty while the poll runs, for a
    cancelled gathering and for one without a date. Gatherings confirmed before confirmed_suggestion
    existed fall back to the suggestion that matches their current date.
    """
    if gathering.status not in (Gathering.Status.OPEN, Gathering.Status.CONFIRMED) or not gathering.gathering_day:
        return []
    if gathering.confirmed_suggestion_id:
        return list(gathering.date_suggestions.exclude(pk=gathering.confirmed_suggestion_id))
    return list(gathering.date_suggestions.exclude(date=gathering.gathering_day, time=gathering.gathering_time))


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


def after_create_url(gathering):
    """Where a new gathering lands: its page inside the Fellowship, else its private admin link."""
    return gathering.public_url() if gathering.fellowship_id else gathering.admin_url()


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
        return redirect(after_create_url(gathering))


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
        return redirect(after_create_url(gathering))


class GatheringManagement:
    """What a manager can change on a gathering: details, settings, the date poll, the status,
    Discord, and deleting it.

    Two pages use it. A gathering without a Fellowship is managed through its private admin link,
    where holding the hash is the right to manage. A Fellowship gathering is managed on its own page
    by the Fellowship admins and GMs. Every form posts an ``action``. ``handle()`` answers with a
    redirect, or with the forms to show again with their errors.
    """

    ACTIONS = frozenset(
        {
            "save_settings",
            "save_optional_info",
            "save_status",
            "discard_scheduling",
            "confirm_suggestion",
            "remove_suggestion",
            "add_date_suggestions",
            "save_discord_settings",
            "announce_discord",
            "delete",
        }
    )

    # Actions of the forms in the manage panels (poll dates, game and session, settings, Discord).
    # The others belong to confirming a date, the status modal or deleting.
    PANEL_ACTIONS = frozenset(
        {
            "add_date_suggestions",
            "remove_suggestion",
            "save_settings",
            "save_optional_info",
            "save_discord_settings",
            "announce_discord",
        }
    )
    PANEL_FORMS = frozenset({"suggestion_formset", "settings_form", "optional_info_form", "discord_form"})

    def __init__(self, request, gathering, *, success_url, deleted_url, panel_url=None):
        """``panel_url`` is where the panel actions return to (default ``success_url``)."""
        self.request = request
        self.gathering = gathering
        self.success_url = success_url
        self.panel_url = panel_url or success_url
        self.deleted_url = deleted_url
        self.action = None

    def settings_form(self, bound=False):
        data, files = (self.request.POST, self.request.FILES) if bound else (None, None)
        return GatheringAdminSettingsForm(data, files, instance=self.gathering, user=self.request.user)

    def optional_info_form(self, bound=False):
        return GatheringAdminOptionalInfoForm(self.request.POST if bound else None, instance=self.gathering)

    def status_form(self, bound=False):
        return GatheringAdminStatusForm(self.request.POST if bound else None, instance=self.gathering)

    def discord_form(self, bound=False):
        return GatheringAdminDiscordForm(self.request.POST if bound else None, instance=self.gathering)

    def suggestion_formset(self, bound=False):
        return SchedulingDateSuggestionFormSet(self.request.POST if bound else None, prefix="admin_suggestions")

    def context(self, **forms):
        """Template context of the manage panels; ``forms`` holds forms to show with their errors."""
        gathering = self.gathering
        context = {
            "settings_form": forms.get("settings_form") or self.settings_form(),
            "optional_info_form": forms.get("optional_info_form") or self.optional_info_form(),
            "status_form": forms.get("status_form") or self.status_form(),
            "discord_form": forms.get("discord_form") or self.discord_form(),
            "suggestion_formset": forms.get("suggestion_formset") or self.suggestion_formset(),
            "can_upload_image": self.request.user.is_authenticated,
            "date_suggestions": self.date_suggestions_with_effects(),
            "confirm_effects": self.confirm_effects(),
            # People who ticked at least one date; a participation without votes has not voted.
            "poll_voter_count": gathering.participations.filter(date_selections__isnull=False).distinct().count(),
        }
        if is_fellowship_poll(gathering):
            context["missing_members"] = fellowship_missing_members(gathering)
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
                "checked": gathering.status == value,
            }
            for value, label in Gathering.Status.choices
        ]
        return context

    def date_suggestions_with_effects(self):
        """The poll's dates, each with what confirming it does (see do_confirm_suggestion).

        ``staying_count`` voted for the date and stays, ``leaving_count`` leaves the party, and
        ``mail_count`` of those who stay get the confirmation mail (Participation.wants_email).
        """
        suggestions = list(self.gathering.date_suggestions.prefetch_related("selections__participation"))
        party_size = self.gathering.participations.count()
        for suggestion in suggestions:
            staying = [selection.participation for selection in suggestion.selections.all()]
            suggestion.staying_count = len(staying)
            suggestion.leaving_count = party_size - len(staying)
            suggestion.mail_count = sum(1 for participation in staying if participation.wants_email)
        return suggestions

    def confirm_effects(self):
        """What confirming a date sends, as notification_service.notify does it.

        CONFIRMED is a one-shot event: a gathering confirmed once before sends nothing again.
        """
        gathering = self.gathering
        sent_before = NotificationEvent.objects.filter(
            gathering=gathering, event=NotificationEvent.Event.CONFIRMED
        ).exists()
        return {
            "sends_nothing": sent_before,
            "posts_to_discord": not sent_before and gathering.post_to_discord and bool(discord_webhook_for(gathering)),
        }

    def done(self):
        return redirect(self.panel_url if self.action in self.PANEL_ACTIONS else self.success_url)

    def handle(self, action):
        """Run a manage ``action``: a response, or a dict of forms to render again with errors."""
        self.action = action
        return getattr(self, f"do_{action}")()

    def do_delete(self):
        request = self.request
        if request.POST.get("confirmation") != "delete":
            messages.error(request, _("Please confirm that you want to permanently delete this gathering."))
            return self.done()
        gathering_id = self.gathering.pk
        self.gathering.delete()
        request.session["claimable_gathering_ids"] = [
            pk for pk in request.session.get("claimable_gathering_ids", []) if pk != gathering_id
        ]
        request.session.modified = True
        messages.success(request, _("Gathering deleted."))
        return redirect(self.deleted_url)

    def do_confirm_suggestion(self):
        request = self.request
        gathering = self.gathering
        suggestion = get_object_or_404(gathering.date_suggestions, pk=request.POST.get("suggestion_id"))
        with transaction.atomic():
            # Claim the poll: of two managers confirming at once, only one gets here, so the other
            # cannot prune the voters of the date that wins.
            claimed = Gathering.objects.filter(pk=gathering.pk, status=Gathering.Status.SCHEDULING).update(
                gathering_day=suggestion.date,
                gathering_time=suggestion.time,
                confirmed_suggestion=suggestion,
                status=Gathering.Status.CONFIRMED,
                updated_at=timezone.now(),
            )
            if not claimed:
                messages.error(request, _("This gathering is no longer in scheduling mode."))
                return self.done()
            # Only those who can make the picked date stay in the party, so the confirmation and its
            # calendar invitation reach exactly them.
            gathering.participations.exclude(date_selections__suggestion=suggestion).delete()
        gathering.refresh_from_db()
        notification_service.notify(gathering, NotificationEvent.Event.CONFIRMED, request=request)
        messages.success(request, _("Gathering confirmed."))
        return self.done()

    def do_remove_suggestion(self):
        if not self.gathering.is_scheduling:
            messages.error(self.request, _("Date suggestions can only be removed while scheduling is active."))
            return self.done()
        suggestion = get_object_or_404(self.gathering.date_suggestions, pk=self.request.POST.get("suggestion_id"))
        suggestion.delete()
        messages.success(self.request, _("Date suggestion removed."))
        return self.done()

    def do_add_date_suggestions(self):
        suggestion_formset = self.suggestion_formset(bound=True)
        if not self.gathering.is_scheduling:
            messages.error(self.request, _("Date suggestions can only be added while scheduling is active."))
            return self.done()
        if not suggestion_formset.is_valid():
            return {"suggestion_formset": suggestion_formset}
        created_count = 0
        for suggestion_form in suggestion_formset:
            if not suggestion_form.cleaned_data:
                continue
            created = self.gathering.date_suggestions.get_or_create(
                date=suggestion_form.cleaned_data["date"],
                time=suggestion_form.cleaned_data.get("time"),
            )[1]
            if created:
                created_count += 1
        if created_count:
            messages.success(self.request, _("Date suggestions added."))
        else:
            messages.info(self.request, _("No new date suggestions were added."))
        return self.done()

    def do_save_status(self):
        request = self.request
        status_form = self.status_form(bound=True)
        previous_status = self.gathering.status
        if self.gathering.is_scheduling and request.POST.get("status") != Gathering.Status.SCHEDULING:
            messages.error(request, _("Confirm that you want to remove the date poll before leaving scheduling mode."))
            return self.done()
        if not status_form.is_valid():
            for error in status_form.errors.get("status", []):
                messages.error(request, error)
            return self.done()
        gathering = self.gathering = status_form.save()
        notified = False
        if gathering.status != previous_status and gathering.is_fixed_date:
            notification_event = {
                Gathering.Status.CONFIRMED: NotificationEvent.Event.CONFIRMED,
                Gathering.Status.CANCELLED: NotificationEvent.Event.CANCELLED,
            }.get(gathering.status)
            if notification_event:
                notified = notification_service.notify(gathering, notification_event, request=request)
        if not notified and gathering.fellowship_id and gathering.status != previous_status:
            event = {
                Gathering.Status.CONFIRMED: FellowshipActivity.Event.GATHERING_CONFIRMED,
                Gathering.Status.CANCELLED: FellowshipActivity.Event.GATHERING_CANCELLED,
            }.get(gathering.status)
            if event:
                gathering.fellowship.record_activity(
                    event,
                    actor=request.user if request.user.is_authenticated else None,
                    gathering=gathering,
                )
        messages.success(request, _("Gathering status saved."))
        return self.done()

    def do_discard_scheduling(self):
        if not self.gathering.is_scheduling:
            messages.error(self.request, _("This gathering is no longer in scheduling mode."))
            return self.done()
        with transaction.atomic():
            self.gathering.discard_scheduling_dates()
            self.gathering.status = Gathering.Status.OPEN
            self.gathering.save(update_fields=["status", "updated_at"])
        messages.success(self.request, _("Date poll removed. The gathering is now open."))
        return self.done()

    def do_save_optional_info(self):
        optional_info_form = self.optional_info_form(bound=True)
        if not optional_info_form.is_valid():
            return {"optional_info_form": optional_info_form}
        self.gathering = optional_info_form.save()
        messages.success(self.request, _("Gathering information saved."))
        return self.done()

    def do_save_discord_settings(self):
        discord_form = self.discord_form(bound=True)
        if not discord_form.is_valid():
            return {"discord_form": discord_form}
        self.gathering = discord_form.save()
        messages.success(self.request, _("Discord notification settings saved."))
        return self.done()

    def do_announce_discord(self):
        discord_form = self.discord_form(bound=True)
        if not discord_form.is_valid():
            return {"discord_form": discord_form}
        self.gathering = discord_form.save()
        if not self.gathering.post_to_discord or not discord_webhook_for(self.gathering):
            messages.error(self.request, _("Enable Discord notifications and add a webhook before announcing."))
        else:
            notification_service.announce_public_link(self.gathering, self.request)
            messages.success(self.request, _("Gathering announced on Discord."))
        return self.done()

    def do_save_settings(self):
        settings_form = self.settings_form(bound=True)
        if not settings_form.is_valid():
            return {"settings_form": settings_form}
        image_uploaded = "image" in self.request.FILES
        self.gathering = settings_form.save()
        if image_uploaded:
            notification_service.notify_admins_image_uploaded(self.gathering, self.request)
        messages.success(self.request, _("Gathering settings saved."))
        return self.done()


class GatheringAdminView(DetailView):
    """The private admin link of a gathering without a Fellowship."""

    model = Gathering
    slug_field = "admin_hash"
    slug_url_kwarg = "admin_hash"
    template_name = "gatherings/gathering_admin.html"

    def dispatch(self, request, *args, **kwargs):
        self.object = self.get_object()
        if self.object.fellowship_id:
            # Fellowship gatherings are managed on their page by role. An old admin link leads there
            # and grants nothing.
            return redirect(self.object.public_url())
        self.management = GatheringManagement(
            request, self.object, success_url=self.object.admin_url(), deleted_url=reverse("base:landing")
        )
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        return self.render_to_response(self.get_context_data())

    def get_context_data(self, **kwargs):
        forms = {key: kwargs.pop(key) for key in list(kwargs) if key.endswith(("_form", "_formset"))}
        context = super().get_context_data(**kwargs)
        context.update(self.management.context(**forms))
        context["public_link"] = self.object.full_public_url(self.request)
        context["admin_link"] = self.object.full_admin_url(self.request)
        return context

    def post(self, request, *args, **kwargs):
        # The settings form of this page posts without an action.
        action = request.POST.get("action") or "save_settings"
        if action not in GatheringManagement.ACTIONS:
            return self.management.done()
        result = self.management.handle(action)
        if isinstance(result, dict):
            return self.render_to_response(self.get_context_data(**result))
        return result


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
    """The public page of a gathering: join it, vote on its dates, leave it.

    A Fellowship gathering lives on its page inside the Fellowship (``FellowshipGatheringView``);
    links to this URL from before lead there.
    """

    form_class = ParticipationForm
    template_name = "gatherings/participate.html"

    def dispatch(self, request, *args, **kwargs):
        self.gathering = get_object_or_404(
            Gathering.objects.select_related("fellowship"), public_hash=kwargs["public_hash"]
        )
        if redirect_url := self.canonical_redirect_url():
            return redirect(redirect_url)
        self.membership = fellowship_membership_for(self.gathering, request.user)
        return super().dispatch(request, *args, **kwargs)

    def canonical_redirect_url(self):
        # Only page views move; a form posted from a page that was open before the move still works.
        if self.gathering.fellowship_id and self.request.method == "GET":
            return self.page_url_with_query()
        return None

    def page_url_with_query(self):
        """The gathering's page with this request's query string; the path is ours, never the visitor's."""
        query = self.request.META.get("QUERY_STRING")
        return f"{self.gathering.public_url()}?{query}" if query else self.gathering.public_url()

    def can_edit_gathering(self):
        if self.gathering.fellowship_id:
            return self.membership is not None and self.membership.membership_type in MANAGING_MEMBERSHIP_TYPES
        return self.request.user.is_authenticated and self.gathering.creator_id == self.request.user.pk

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
        context["can_edit_gathering"] = self.can_edit_gathering()
        context["participations"] = self.gathering.participations.all()
        context["current_participation"] = self.get_current_participation()
        if is_fellowship_poll(self.gathering) and self.membership:
            context.update(poll_vote_context(self.gathering, context["current_participation"], self.membership))
        if is_fellowship_poll(self.gathering):
            context["fellowship_poll"] = fellowship_poll_access(self.request, self.gathering, self.membership)
        if self.gathering.is_scheduling and context["current_participation"]:
            context.setdefault("selection_form", self.get_selection_form(context["current_participation"]))
        context["is_full"] = self.gathering.has_reached_maximum
        context["other_poll_dates"] = other_poll_dates(self.gathering)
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
            return redirect(self.gathering.public_url())
        if request.POST.get("action") == "update_dates":
            participation = self.get_current_participation()
            if not participation or not self.gathering.is_scheduling:
                return redirect(self.gathering.public_url())
            if error := poll_voting_error(self.gathering, self.membership):
                messages.error(request, error)
                return redirect(self.gathering.public_url())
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
                return redirect(self.gathering.public_url())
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
            return redirect(self.gathering.public_url())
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
        return redirect(self.gathering.public_url())


class FellowshipGatheringView(ParticipateView):
    """The one page of a Fellowship gathering, at ``/fellowships/<slug>/<public_hash>/``.

    Members take part as on any gathering page, and visitors who are not members get their way in.
    Fellowship admins and GMs also manage the gathering here, by their role: there is no admin
    link to share. Manage actions from anyone else are refused.
    """

    def canonical_redirect_url(self):
        # A wrong slug (the gathering moved) or a gathering without a Fellowship: go to its real page.
        return self.page_url_with_query() if self.request.path != self.gathering.public_url() else None

    def get_management(self):
        if not hasattr(self, "_management"):
            self._management = None
            if self.can_edit_gathering():
                page = self.gathering.public_url()
                self._management = GatheringManagement(
                    self.request,
                    self.gathering,
                    success_url=page,
                    panel_url=f"{page}#manage",
                    deleted_url=self.gathering.fellowship.get_absolute_url(),
                )
        return self._management

    def get_context_data(self, **kwargs):
        forms = {
            key: kwargs.pop(key)
            for key in list(kwargs)
            if key.endswith(("_form", "_formset")) and key != "selection_form"
        }
        context = super().get_context_data(**kwargs)
        context["page_link"] = self.request.build_absolute_uri(self.gathering.public_url())
        context["fellowship_member"] = self.membership is not None
        if management := self.get_management():
            context.update(management.context(**forms))
            context["can_manage"] = True
            # A panel form with errors opens on the Manage tab; without JS too.
            context["manage_tab_active"] = bool(GatheringManagement.PANEL_FORMS & forms.keys())
            # Someone else's poll: the poll panel says whose it is and why this manager may confirm it.
            if self.gathering.creator_id != self.request.user.pk:
                creator = self.gathering.creator
                context["poll_starter"] = creator.display_name if creator else self.gathering.gm_name
                context["manager_role"] = self.membership.membership_type
        return context

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        if action not in GatheringManagement.ACTIONS:
            return super().post(request, *args, **kwargs)
        management = self.get_management()
        if not management:
            raise PermissionDenied
        result = management.handle(action)
        if isinstance(result, dict):
            form = self.form_class(gathering=self.gathering)
            return self.render_to_response(self.get_context_data(form=form, **result))
        return result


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
            return redirect(self.gathering.public_url())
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
