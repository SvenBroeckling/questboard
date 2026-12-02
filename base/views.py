import logging
from datetime import time, timedelta

from django.conf import settings
from django.db.models import Count, F, Q
from django.http import HttpResponseBadRequest, HttpResponseServerError
from django.template import loader
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from fellowships.models import Fellowship, FellowshipMembership
from fellowships.services import fellowship_activity_context
from gatherings.models import Gathering
from profiles.models import RPGSystemSuggestion, User

logger = logging.getLogger(__name__)

# "Waiting for you" on the dashboard shows this many gatherings and says when there are more.
WAITING_GATHERINGS_SHOWN = 5


class LandingView(TemplateView):
    """Map hero and public directories for guests, the one dashboard for signed-in users."""

    template_name = "base/landing.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        public_fellowships = Fellowship.objects.filter(is_public=True).annotate(
            member_count=Count("memberships", distinct=True)
        )
        public_profiles = User.objects.filter(is_public=True)
        if user.is_authenticated:
            context.update(self._dashboard_context(user))
            public_fellowships = public_fellowships.exclude(memberships__user=user)
            public_profiles = public_profiles.exclude(pk=user.pk)
        else:
            context["demo_dates"] = self._demo_dates()
        context["public_fellowships"] = public_fellowships.order_by("name")[:6]
        context["public_profiles"] = public_profiles.order_by("username")[:6]
        return context

    def _dashboard_context(self, user):
        today = timezone.localdate()
        mine = (
            Gathering.objects.filter(Q(creator=user) | Q(participations__user=user))
            .select_related("fellowship")
            .distinct()
        )
        context = {
            # Dated gatherings first, soonest on top, then polls and open gatherings without a date.
            "upcoming_gatherings": mine.filter(Q(gathering_day__isnull=True) | Q(gathering_day__gte=today)).order_by(
                F("gathering_day").asc(nulls_last=True), "gathering_time", "-created_at"
            ),
            "past_gatherings": mine.filter(gathering_day__lt=today).order_by("-gathering_day", "-gathering_time"),
            # Expanded panels and pagination live in the query string so the page
            # can be linked, reloaded and navigated back to in the state it was in.
            "show_past_gatherings": self.request.GET.get("past") == "1",
            # Fellowship gatherings that still need an answer from this user. One more than shown
            # is fetched so the panel can say that the list goes on.
            "waiting_gatherings": list(
                Gathering.objects.filter(
                    fellowship__memberships__user=user,
                    status__in=[Gathering.Status.OPEN, Gathering.Status.SCHEDULING],
                )
                .filter(Q(gathering_day__isnull=True) | Q(gathering_day__gte=today))
                .exclude(creator=user)
                .exclude(participations__user=user)
                .select_related("fellowship")
                .distinct()
                .order_by(F("gathering_day").asc(nulls_last=True), "gathering_time", "-created_at")[
                    : WAITING_GATHERINGS_SHOWN + 1
                ]
            ),
            "my_fellowships": (
                FellowshipMembership.objects.filter(user=user)
                .select_related("fellowship")
                .annotate(
                    member_count=Count("fellowship__memberships", distinct=True),
                    own_availability_count=Count(
                        "fellowship__availabilities",
                        filter=Q(
                            fellowship__availabilities__user=user,
                            fellowship__availabilities__date__gte=today,
                        ),
                        distinct=True,
                    ),
                )
                .order_by("fellowship__name")
            ),
            "claimable_count": Gathering.claimable_for_session(self.request).count(),
        }
        context["waiting_has_more"] = len(context["waiting_gatherings"]) > WAITING_GATHERINGS_SHOWN
        context["waiting_gatherings"] = context["waiting_gatherings"][:WAITING_GATHERINGS_SHOWN]
        context.update(fellowship_activity_context(user, self.request.GET.get("activity_page"), cumulative=True))
        if user.is_staff and user.has_perm("profiles.change_rpgsystemsuggestion"):
            context["pending_rpg_suggestions"] = (
                RPGSystemSuggestion.objects.filter(status=RPGSystemSuggestion.Status.PENDING)
                .select_related("submitted_by", "suggested_system")
                .order_by("-created_at")[:5]
            )
        return context

    @staticmethod
    def _demo_dates():
        """Next Thursday, Friday and Saturday evening for the example poll in the hero."""
        today = timezone.localdate()
        days_to_thursday = (3 - today.weekday()) % 7 or 7
        thursday = today + timedelta(days=days_to_thursday)
        evening = time(19, 0)
        return [
            {"pk": "demo-1", "date": thursday, "time": evening, "count": 2, "voters": ["Mara", "Jonas"]},
            {
                "pk": "demo-2",
                "date": thursday + timedelta(days=1),
                "time": evening,
                "count": 4,
                "voters": ["Mara", "Jonas", "Lea", "Tobi"],
                "leading": True,
            },
            {"pk": "demo-3", "date": thursday + timedelta(days=2), "time": evening, "count": 1, "voters": ["Lea"]},
        ]


class ImprintView(TemplateView):
    template_name = "base/imprint.html"


class PrivacyView(TemplateView):
    template_name = "base/privacy.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            mail_keep_sent_days=settings.MAIL_QUEUE_KEEP_SENT_DAYS,
            mail_keep_unsent_days=settings.MAIL_QUEUE_KEEP_UNSENT_DAYS,
            **kwargs,
        )


class ServerErrorTestView(View):
    """Fails on purpose, to check error pages and error mail in production."""

    def get(self, request, *args, **kwargs):
        raise NotImplementedError("Intentional server error from the /500/ test URL.")


def _render_error_page(template_name, response_class, fallback):
    # Rendered without the request, so no context processor can hit the
    # database or the Host header while we are already handling an error.
    try:
        content = loader.get_template(template_name).render()
    except Exception:
        logger.exception("Could not render error page %s", template_name)
        content = fallback
    return response_class(content)


def bad_request(request, exception=None):
    return _render_error_page("base/400.html", HttpResponseBadRequest, "<h1>Bad Request (400)</h1>")


def server_error(request):
    return _render_error_page("base/500.html", HttpResponseServerError, "<h1>Server Error (500)</h1>")
