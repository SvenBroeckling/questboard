import calendar
from datetime import date, datetime

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.db.models import Count
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, DetailView, View
from django_htmx.http import HttpResponseClientRedirect

from gatherings.forms import FixedFellowshipGatheringCreateForm
from gatherings.models import Gathering, NotificationEvent, Participation
from gatherings.services import notification_service

from .forms import (
    EmailInvitationForm,
    FellowshipDiscordForm,
    FellowshipForm,
    FellowshipImageForm,
    FellowshipMembershipTypeForm,
    FellowshipVisibilityForm,
)
from .models import (
    INVITATION_VALID_DAYS,
    Fellowship,
    FellowshipAccessRequest,
    FellowshipActivity,
    FellowshipAvailability,
    FellowshipInvitation,
    FellowshipMembership,
)
from .services import send_access_request_notification, send_invitation_email
from .utils import safe_next_url


def calendar_months_for(fellowship, user, year, month_numbers):
    """Return simple template-friendly months with availability and gatherings."""
    member_count = fellowship.memberships.count()
    start = date(year, min(month_numbers), 1)
    end_month = max(month_numbers)
    end = date(year + (end_month == 12), (end_month % 12) + 1, 1)
    availability_counts = {
        row["date"]: row["count"]
        for row in fellowship.availabilities.filter(date__gte=start, date__lt=end)
        .values("date")
        .annotate(count=Count("id"))
    }
    own_dates = set(
        fellowship.availabilities.filter(user=user, date__gte=start, date__lt=end).values_list("date", flat=True)
    )
    available_members_by_date = {}
    for availability in (
        fellowship.availabilities.filter(date__gte=start, date__lt=end)
        .select_related("user")
        .order_by("user__name", "user__username")
    ):
        available_members_by_date.setdefault(availability.date, []).append(availability.user)
    gatherings_by_date = {}
    for gathering in (
        Gathering.objects.filter(fellowship=fellowship, gathering_day__gte=start, gathering_day__lt=end)
        .exclude(status=Gathering.Status.CANCELLED)
        .select_related("fellowship")
    ):
        gatherings_by_date.setdefault(gathering.gathering_day, []).append(gathering)

    today = timezone.localdate()
    result = []
    for month in month_numbers:
        weeks = []
        for week in calendar.Calendar(firstweekday=0).monthdatescalendar(year, month):
            days = []
            for current_date in week:
                gatherings = gatherings_by_date.get(current_date, [])
                days.append(
                    {
                        "date": current_date,
                        "in_month": current_date.month == month,
                        "is_today": current_date == today,
                        "availability_count": availability_counts.get(current_date, 0),
                        "all_members_available": (
                            member_count > 0 and availability_counts.get(current_date, 0) == member_count
                        ),
                        "member_count": member_count,
                        "available_members": available_members_by_date.get(current_date, []),
                        "is_own_availability": current_date in own_dates,
                        "gatherings": gatherings,
                        "create_url": (
                            f"{reverse('gatherings:create')}?fellowship={fellowship.pk}&date={current_date.isoformat()}"
                        ),
                        "label": date_format(current_date, "l, j. F Y"),
                    }
                )
            weeks.append(days)
        result.append(
            {
                "label": date_format(date(year, month, 1), "F Y"),
                "weeks": weeks,
                "is_current_month": (year, month) == (today.year, today.month),
            }
        )
    return result


def invite_by_email(fellowship, form, request):
    """Create, log and mail the invitation of a valid EmailInvitationForm; returns it."""
    invitation = form.save(commit=False)
    invitation.fellowship = fellowship
    invitation.invited_by = request.user
    invitation.save()
    fellowship.record_activity(
        FellowshipActivity.Event.INVITATION_CREATED,
        actor=request.user,
        payload={"email": invitation.email},
    )
    send_invitation_email(invitation, request)
    return invitation


def create_share_link(fellowship, user):
    """Create and log a share-link invitation: no email, anyone with the link may join."""
    invitation = FellowshipInvitation.objects.create(fellowship=fellowship, invited_by=user)
    fellowship.record_activity(FellowshipActivity.Event.INVITATION_CREATED, actor=user)
    return invitation


def share_link_for(fellowship, user):
    """The share link with the latest expiry that still works, else a new one; returns (link, created).

    Reusing a live link keeps the number of links in circulation down. The manage page lists
    and revokes them.
    """
    current = (
        fellowship.invitations.filter(email="", revoked_at__isnull=True, expires_at__gt=timezone.now())
        .order_by("-expires_at")
        .first()
    )
    if current:
        return current, False
    return create_share_link(fellowship, user), True


def preview_month_range(today):
    """The three months the Fellowship page previews, and the half-open date range they span."""
    months = [((today.month - 1 + offset) % 12) + 1 for offset in range(3)]
    # Do not wrap a compact preview over the new year; show the rest of this year instead.
    if months != sorted(months):
        months = list(range(today.month, 13))
    end_month = months[-1]
    start = date(today.year, months[0], 1)
    end = date(today.year + (end_month == 12), (end_month % 12) + 1, 1)
    return months, start, end


def own_availability_count(fellowship, user, start, end):
    """How many days this member marked in the half-open range, for the availability hint."""
    return fellowship.availabilities.filter(user=user, date__gte=start, date__lt=end).count()


class FellowshipCreateView(LoginRequiredMixin, CreateView):
    form_class = FellowshipForm
    template_name = "fellowships/fellowship_form.html"

    def form_valid(self, form):
        self.object = Fellowship.create_for_user(user=self.request.user, **form.cleaned_data)
        messages.success(self.request, _("Fellowship created."))
        return redirect(self.object)


class FellowshipDetailView(DetailView):
    model = Fellowship
    template_name = "fellowships/fellowship_detail.html"

    def get_template_names(self):
        is_member = (
            self.request.user.is_authenticated
            and FellowshipMembership.objects.filter(
                fellowship=self.object,
                user=self.request.user,
            ).exists()
        )
        if not self.object.is_public and not is_member:
            return ["fellowships/fellowship_private.html"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        is_member = (
            self.request.user.is_authenticated
            and FellowshipMembership.objects.filter(
                fellowship=self.object,
                user=self.request.user,
            ).exists()
        )
        context["is_member"] = is_member
        context["can_view_fellowship"] = self.object.is_public or is_member
        if not context["can_view_fellowship"]:
            if self.request.user.is_authenticated:
                context["access_request"] = FellowshipAccessRequest.objects.filter(
                    fellowship=self.object,
                    user=self.request.user,
                ).first()
            return context
        context["memberships"] = self.object.memberships.select_related("user")
        context["calendar_memberships"] = self.object.memberships.select_related("user").order_by(
            "user__name", "user__username"
        )
        context["gatherings"] = self.object.gatherings.select_related("creator").annotate(
            participant_count=Count("participations")
        )
        context["activities"] = self.object.activities.select_related("actor", "gathering__fellowship")[:10]
        context["is_admin"] = (
            self.request.user.is_authenticated
            and FellowshipMembership.objects.filter(
                fellowship=self.object,
                user=self.request.user,
                membership_type=FellowshipMembership.Type.ADMIN,
            ).exists()
        )
        if context["is_admin"]:
            context["pending_access_request_count"] = self.object.access_requests.filter(
                status=FellowshipAccessRequest.Status.PENDING
            ).count()
        # Inviting is an admin right, as on the manage page.
        context["can_invite"] = context["is_admin"] and not self.object.is_closed
        if context["can_invite"]:
            context["invite_form"] = EmailInvitationForm(prefix=FellowshipInviteView.form_prefix)
            context["invitation_valid_days"] = INVITATION_VALID_DAYS
        context["can_create_gathering"] = (
            self.request.user.is_authenticated
            and FellowshipMembership.objects.filter(
                fellowship=self.object,
                user=self.request.user,
                membership_type__in=[FellowshipMembership.Type.ADMIN, FellowshipMembership.Type.GM],
            ).exists()
        )
        if is_member:
            today = timezone.localdate()
            preview_months, preview_start, preview_end = preview_month_range(today)
            context["calendar_preview_months"] = calendar_months_for(
                self.object, self.request.user, today.year, preview_months
            )
            context["own_availability_count"] = own_availability_count(
                self.object, self.request.user, preview_start, preview_end
            )
            calendar_url = reverse("fellowships:calendar", kwargs={"slug": self.object.slug})
            context["calendar_edit_url"] = f"{calendar_url}?edit=1"
        return context


class FellowshipCalendarView(LoginRequiredMixin, DetailView):
    model = Fellowship
    template_name = "fellowships/fellowship_calendar.html"

    def get_object(self, queryset=None):
        fellowship = super().get_object(queryset)
        if not FellowshipMembership.objects.filter(fellowship=fellowship, user=self.request.user).exists():
            raise Http404
        return fellowship

    def get_template_names(self):
        if self.request.htmx:
            return ["fellowships/partials/calendar_months.html"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        try:
            year = int(self.request.GET.get("year", timezone.localdate().year))
        except (TypeError, ValueError):
            year = timezone.localdate().year
        year = max(2000, min(2100, year))
        context.update(
            {
                "calendar_months": calendar_months_for(self.object, self.request.user, year, range(1, 13)),
                "calendar_year": year,
                "previous_year": year - 1,
                "next_year": year + 1,
                # Deep links such as the Fellowship page hint may open the calendar ready for input.
                "calendar_editing": self.request.GET.get("edit") == "1",
                "own_availability_count": own_availability_count(
                    self.object, self.request.user, date(year, 1, 1), date(year + 1, 1, 1)
                ),
                "calendar_memberships": self.object.memberships.select_related("user").order_by(
                    "user__name", "user__username"
                ),
                "can_create_gathering": FellowshipMembership.objects.filter(
                    fellowship=self.object,
                    user=self.request.user,
                    membership_type__in=[FellowshipMembership.Type.ADMIN, FellowshipMembership.Type.GM],
                ).exists(),
            }
        )
        return context


class FellowshipAvailabilityToggleView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        fellowship = get_object_or_404(Fellowship, slug=kwargs["slug"])
        if not FellowshipMembership.objects.filter(fellowship=fellowship, user=request.user).exists():
            raise Http404
        try:
            available_date = datetime.strptime(request.POST["date"], "%Y-%m-%d").date()
        except (KeyError, ValueError):
            return JsonResponse({"error": _("Invalid date.")}, status=400)
        availability, created = FellowshipAvailability.objects.get_or_create(
            fellowship=fellowship, user=request.user, date=available_date
        )
        if not created:
            availability.delete()
        count = fellowship.availabilities.filter(date=available_date).count()
        return JsonResponse({"available": created, "count": count})


class FixedFellowshipGatheringCreateView(LoginRequiredMixin, View):
    """Create a confirmed, fixed-date gathering from the Fellowship calendar."""

    def post(self, request, *args, **kwargs):
        fellowship = get_object_or_404(Fellowship, slug=kwargs["slug"], closed_at__isnull=True)
        if not FellowshipMembership.objects.filter(
            fellowship=fellowship,
            user=request.user,
            membership_type__in=[FellowshipMembership.Type.ADMIN, FellowshipMembership.Type.GM],
        ).exists():
            raise Http404

        form = FixedFellowshipGatheringCreateForm(request.POST, fellowship=fellowship)
        if not form.is_valid():
            messages.error(request, _("The fixed gathering could not be created. Please check the details."))
            return redirect("fellowships:calendar", slug=fellowship.slug)

        with transaction.atomic():
            gathering = Gathering.objects.create(
                fellowship=fellowship,
                creator=request.user,
                gm_name=request.user.display_name,
                session_name=form.cleaned_data["session_name"],
                gathering_day=form.cleaned_data["gathering_date"],
                gathering_time=form.cleaned_data["gathering_time"],
                minimum_players=1,
                game_system="Custom RPG",
                status=Gathering.Status.CONFIRMED,
            )
            participations = []
            used_nicknames = set()
            for membership in form.cleaned_data["members"]:
                nickname = membership.user.display_name
                if nickname in used_nicknames:
                    nickname = membership.user.get_username()
                used_nicknames.add(nickname)
                participations.append(
                    Participation(
                        gathering=gathering,
                        user=membership.user,
                        nickname=nickname,
                        email=membership.user.email,
                        notifications_enabled=(
                            form.cleaned_data["notify_participants"]
                            and membership.user.notify_by_email
                            and bool(membership.user.email)
                        ),
                    )
                )
            Participation.objects.bulk_create(participations)
            fellowship.record_activity(
                FellowshipActivity.Event.GATHERING_CREATED,
                actor=request.user,
                gathering=gathering,
            )
        notification_service.notify_admins_gathering_created(gathering, request)
        if form.cleaned_data["notify_participants"]:
            notification_service.notify(gathering, NotificationEvent.Event.CONFIRMED, request=request)
        messages.success(request, _("Fixed gathering created."))
        return redirect(gathering.public_url())


class FellowshipAccessRequestView(LoginRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        self.fellowship = get_object_or_404(Fellowship, slug=kwargs["slug"])
        # A poll page sends visitors here with ``next`` so they land back on the poll afterwards.
        self.next_url = safe_next_url(request, self.fellowship.get_absolute_url())
        if request.user.is_authenticated and self._already_has_access(request.user):
            return redirect(self.next_url)
        return super().dispatch(request, *args, **kwargs)

    def _already_has_access(self, user):
        """A public Fellowship, or one the user is already in, needs no request."""
        return (
            self.fellowship.is_public
            or FellowshipMembership.objects.filter(
                fellowship=self.fellowship,
                user=user,
            ).exists()
        )

    def get(self, request, *args, **kwargs):
        access_request = FellowshipAccessRequest.objects.filter(
            fellowship=self.fellowship,
            user=request.user,
        ).first()
        return self.render_confirm(access_request)

    def post(self, request, *args, **kwargs):
        if self.fellowship.is_closed:
            messages.error(request, _("This Fellowship is closed."))
            return redirect(self.next_url)
        access_request, created = FellowshipAccessRequest.objects.get_or_create(
            fellowship=self.fellowship,
            user=request.user,
        )
        if created:
            self.notify_admins(access_request)
            messages.success(request, _("Your access request has been sent."))
        return redirect(self.next_url)

    def render_confirm(self, access_request):
        return render(
            self.request,
            "fellowships/access_request_confirm.html",
            {"fellowship": self.fellowship, "access_request": access_request},
        )

    def notify_admins(self, access_request):
        send_access_request_notification(access_request, self.request)


class FellowshipManageView(LoginRequiredMixin, DetailView):
    model = Fellowship
    template_name = "fellowships/fellowship_manage.html"

    def get_object(self, queryset=None):
        fellowship = super().get_object(queryset)
        if not FellowshipMembership.objects.filter(
            fellowship=fellowship,
            user=self.request.user,
            membership_type=FellowshipMembership.Type.ADMIN,
        ).exists():
            raise Http404
        return fellowship

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["memberships"] = self.object.memberships.select_related("user")
        context["membership_types"] = FellowshipMembership.Type.choices
        context["invitations"] = self.object.invitations.select_related("invited_by", "accepted_by")
        context["access_requests"] = self.object.access_requests.filter(
            status=FellowshipAccessRequest.Status.PENDING
        ).select_related("user")
        context.setdefault("email_form", EmailInvitationForm())
        context.setdefault("image_form", FellowshipImageForm(instance=self.object))
        context.setdefault("visibility_form", FellowshipVisibilityForm(instance=self.object))
        context.setdefault("discord_form", FellowshipDiscordForm(instance=self.object))
        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        action = request.POST.get("action")
        if action == "save_visibility":
            visibility_form = FellowshipVisibilityForm(request.POST, instance=self.object)
            if not visibility_form.is_valid():
                return self.render_to_response(self.get_context_data(visibility_form=visibility_form))
            visibility_form.save()
            messages.success(request, _("Fellowship visibility saved."))
            return redirect("fellowships:manage", pk=self.object.pk)
        if self.object.is_closed:
            messages.error(request, _("This Fellowship is closed."))
            return redirect("fellowships:manage", pk=self.object.pk)
        if action == "email_invite":
            return self.create_email_invitation()
        if action == "save_discord":
            discord_form = FellowshipDiscordForm(request.POST, instance=self.object)
            if not discord_form.is_valid():
                return self.render_to_response(self.get_context_data(discord_form=discord_form))
            discord_form.save()
            messages.success(request, _("Discord settings saved."))
            return redirect("fellowships:manage", pk=self.object.pk)
        if action == "save_image":
            image_form = FellowshipImageForm(self.request.POST, self.request.FILES, instance=self.object)
            if not image_form.is_valid():
                return self.render_to_response(self.get_context_data(image_form=image_form))
            image_form.save()
            messages.success(request, _("Fellowship image saved."))
            return redirect("fellowships:manage", pk=self.object.pk)
        if action == "link_invite":
            return self.create_link_invitation()
        if action == "revoke_invite":
            invitation = get_object_or_404(self.object.invitations, pk=request.POST.get("invitation_id"))
            if invitation.is_valid:
                invitation.revoked_at = timezone.now()
                invitation.save(update_fields=["revoked_at"])
                self.object.record_activity(FellowshipActivity.Event.INVITATION_REVOKED, actor=request.user)
                messages.success(request, _("Invitation revoked."))
            return redirect("fellowships:manage", pk=self.object.pk)
        if action in {"approve_access_request", "reject_access_request"}:
            access_request = get_object_or_404(
                self.object.access_requests.filter(status=FellowshipAccessRequest.Status.PENDING),
                pk=request.POST.get("access_request_id"),
            )
            with transaction.atomic():
                access_request.status = (
                    FellowshipAccessRequest.Status.APPROVED
                    if action == "approve_access_request"
                    else FellowshipAccessRequest.Status.REJECTED
                )
                access_request.resolved_at = timezone.now()
                access_request.resolved_by = request.user
                access_request.save(update_fields=["status", "resolved_at", "resolved_by"])
                if access_request.status == FellowshipAccessRequest.Status.APPROVED:
                    membership, created = FellowshipMembership.objects.get_or_create(
                        fellowship=self.object,
                        user=access_request.user,
                    )
                    if created:
                        self.object.record_activity(FellowshipActivity.Event.MEMBER_JOINED, actor=access_request.user)
            messages.success(
                request,
                _("Access request approved.")
                if access_request.status == FellowshipAccessRequest.Status.APPROVED
                else _("Access request rejected."),
            )
            return redirect("fellowships:manage", pk=self.object.pk)
        if action == "remove_member":
            membership = get_object_or_404(self.object.memberships, pk=request.POST.get("membership_id"))
            if (
                membership.is_admin
                and not self.object.memberships.exclude(pk=membership.pk)
                .filter(membership_type=FellowshipMembership.Type.ADMIN)
                .exists()
            ):
                messages.error(request, _("The last Fellowship admin cannot be removed."))
            else:
                removed_user = membership.user
                membership.delete()
                self.object.record_activity(
                    FellowshipActivity.Event.MEMBER_REMOVED,
                    actor=request.user,
                    payload={"user_id": removed_user.pk, "display_name": removed_user.display_name},
                )
                messages.success(request, _("Member removed."))
            return redirect("fellowships:manage", pk=self.object.pk)
        if action == "change_member_type":
            membership = get_object_or_404(self.object.memberships, pk=request.POST.get("membership_id"))
            previous_type = membership.membership_type
            form = FellowshipMembershipTypeForm(request.POST, instance=membership)
            if not form.is_valid():
                messages.error(request, _("Choose a valid membership type."))
                return redirect("fellowships:manage", pk=self.object.pk)
            new_type = form.cleaned_data["membership_type"]
            if (
                previous_type == FellowshipMembership.Type.ADMIN
                and new_type != FellowshipMembership.Type.ADMIN
                and not self.object.memberships.exclude(pk=membership.pk)
                .filter(membership_type=FellowshipMembership.Type.ADMIN)
                .exists()
            ):
                messages.error(request, _("The last Fellowship admin must remain an admin."))
                return redirect("fellowships:manage", pk=self.object.pk)
            if previous_type != new_type:
                membership.membership_type = new_type
                membership.save(update_fields=["membership_type"])
                self.object.record_activity(
                    FellowshipActivity.Event.MEMBER_TYPE_CHANGED,
                    actor=request.user,
                    payload={"user_id": membership.user_id, "membership_type": new_type},
                )
                messages.success(request, _("Membership type updated."))
            return redirect("fellowships:manage", pk=self.object.pk)
        if action == "close":
            self.object.closed_at = timezone.now()
            self.object.save(update_fields=["closed_at"])
            self.object.record_activity(FellowshipActivity.Event.CLOSED, actor=request.user)
            messages.success(request, _("Fellowship closed."))
            return redirect(self.object)
        raise Http404

    def create_email_invitation(self):
        form = EmailInvitationForm(self.request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(email_form=form))
        invite_by_email(self.object, form, self.request)
        messages.success(self.request, _("Email invitation sent."))
        return redirect("fellowships:manage", pk=self.object.pk)

    def create_link_invitation(self):
        create_share_link(self.object, self.request.user)
        messages.success(self.request, _("Shareable invitation link created."))
        return redirect("fellowships:manage", pk=self.object.pk)


class FellowshipAdminActionMixin(LoginRequiredMixin):
    """POST-only actions of the detail page for admins of an open Fellowship."""

    http_method_names = ["post"]

    def get_fellowship(self, slug):
        fellowship = get_object_or_404(Fellowship, slug=slug)
        if not FellowshipMembership.objects.filter(
            fellowship=fellowship,
            user=self.request.user,
            membership_type=FellowshipMembership.Type.ADMIN,
        ).exists():
            raise Http404
        return fellowship

    def back_to(self, fellowship):
        if self.request.htmx:
            return HttpResponseClientRedirect(fellowship.get_absolute_url())
        return redirect(fellowship)


class FellowshipInviteView(FellowshipAdminActionMixin, View):
    """The invite modal of the detail page: the manage page's email invitation, for admins only.

    With HTMX an invalid address re-renders the form inside the modal; everything else returns
    to the detail page with a message.
    """

    form_prefix = "invite"

    def post(self, request, slug):
        fellowship = self.get_fellowship(slug)
        if fellowship.is_closed:
            messages.error(request, _("This Fellowship is closed."))
            return self.back_to(fellowship)
        form = EmailInvitationForm(request.POST, prefix=self.form_prefix)
        if not form.is_valid():
            if request.htmx:
                return render(
                    request,
                    "fellowships/partials/invite_member_form.html",
                    {"fellowship": fellowship, "invite_form": form, "invitation_valid_days": INVITATION_VALID_DAYS},
                )
            messages.error(request, _("The invitation was not sent. Please check the email address."))
            return self.back_to(fellowship)
        invitation = invite_by_email(fellowship, form, request)
        messages.success(request, _("Invitation sent to %(email)s.") % {"email": invitation.email})
        return self.back_to(fellowship)


class FellowshipShareLinkView(FellowshipAdminActionMixin, View):
    """The share-link part of the invite modal: shows the live share link, or creates one.

    With HTMX the link replaces the button inside the modal; without it the admin lands on
    the manage page, which lists the link with a copy button.
    """

    def post(self, request, slug):
        fellowship = self.get_fellowship(slug)
        if fellowship.is_closed:
            messages.error(request, _("This Fellowship is closed."))
            return self.back_to(fellowship)
        invitation, created = share_link_for(fellowship, request.user)
        if not request.htmx:
            if created:
                messages.success(request, _("Shareable invitation link created."))
            return redirect(f"{reverse('fellowships:manage', kwargs={'pk': fellowship.pk})}#invitations")
        return render(
            request,
            "fellowships/partials/invite_share_link.html",
            {
                "fellowship": fellowship,
                "share_link": invitation,
                "share_link_created": created,
                "share_url": request.build_absolute_uri(
                    reverse("fellowships:accept", kwargs={"token": invitation.token})
                ),
            },
        )


class FellowshipJoinView(View):
    """Join a Fellowship as a player through the link to one of its open date polls.

    Fellowship admins opt in with ``poll_links_admit_members``. The poll's public hash is the
    capability, so it has to name a date poll of this Fellowship that is still collecting votes.
    """

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        fellowship = get_object_or_404(
            Fellowship, slug=kwargs["slug"], closed_at__isnull=True, poll_links_admit_members=True
        )
        gathering = get_object_or_404(
            Gathering,
            fellowship=fellowship,
            public_hash=request.POST.get("gathering") or request.GET.get("gathering") or "",
            status=Gathering.Status.SCHEDULING,
        )
        next_url = safe_next_url(request, gathering.public_url())
        if not request.user.is_authenticated:
            return redirect_to_login(next_url)
        with transaction.atomic():
            membership, created = FellowshipMembership.objects.get_or_create(
                fellowship=fellowship,
                user=request.user,
                defaults={"membership_type": FellowshipMembership.Type.PLAYER},
            )
            if created:
                # An open request would otherwise wait for an admin although the user is already in.
                fellowship.access_requests.filter(
                    user=request.user, status=FellowshipAccessRequest.Status.PENDING
                ).update(status=FellowshipAccessRequest.Status.APPROVED, resolved_at=timezone.now())
                fellowship.record_activity(
                    FellowshipActivity.Event.MEMBER_JOINED, actor=request.user, gathering=gathering
                )
        if created:
            messages.success(request, _("You joined %(fellowship)s.") % {"fellowship": fellowship.name})
        return redirect(next_url)


class FellowshipInvitationAcceptView(View):
    def dispatch(self, request, *args, **kwargs):
        self.invitation = get_object_or_404(
            FellowshipInvitation.objects.select_related("fellowship"), token=kwargs["token"]
        )
        if not request.user.is_authenticated:
            return redirect(f"{reverse('django_registration_register')}?invitation={self.invitation.token}")
        if rejection := self._rejection_for(request.user):
            return rejection
        return super().dispatch(request, *args, **kwargs)

    def _rejection_for(self, user):
        """Return a redirect when this user may not act on the invitation."""
        if not self.invitation.can_be_accepted_by(user):
            messages.error(self.request, _("This invitation is no longer valid."))
            return redirect("base:landing")
        if self.invitation.email and self.invitation.email.casefold() != user.email.casefold():
            messages.error(self.request, _("This invitation was sent to a different email address."))
            return redirect("base:landing")
        return None

    def get(self, request, *args, **kwargs):
        return self.render_confirm()

    def post(self, request, *args, **kwargs):
        fellowship, created = self.invitation.accept_for_user(request.user)
        if not fellowship:
            messages.error(request, _("This invitation is no longer valid."))
            return redirect("base:landing")
        messages.success(request, _("You joined %(fellowship)s.") % {"fellowship": fellowship.name})
        return redirect(fellowship)

    def render_confirm(self):
        return render(self.request, "fellowships/invitation_confirm.html", {"invitation": self.invitation})
