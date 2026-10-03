import logging

from django.db.models import Count, Q
from django.http import HttpResponseBadRequest, HttpResponseServerError
from django.template import loader
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from gatherings.models import Gathering
from fellowships.models import Fellowship, FellowshipMembership
from fellowships.services import fellowship_activity_context
from profiles.models import RPGSystemSuggestion, User

logger = logging.getLogger(__name__)


class LandingView(TemplateView):
    template_name = "base/landing.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.is_authenticated:
            context["my_fellowships"] = (
                FellowshipMembership.objects.filter(
                    user=self.request.user,
                )
                .select_related("fellowship")
                .annotate(
                    member_count=Count("fellowship__memberships", distinct=True),
                    own_availability_count=Count(
                        "fellowship__availabilities",
                        filter=Q(
                            fellowship__availabilities__user=self.request.user,
                            fellowship__availabilities__date__gte=timezone.localdate(),
                        ),
                        distinct=True,
                    ),
                )
                .order_by("fellowship__name")[:6]
            )
            context["next_sessions"] = (
                Gathering.objects.filter(
                    Q(creator=self.request.user) | Q(participations__user=self.request.user)
                )
                .exclude(status=Gathering.Status.CANCELLED)
                .filter(gathering_day__isnull=False)
                .filter(gathering_day__gte=timezone.localdate())
                .distinct()
                .order_by("gathering_day", "gathering_time")[:3]
            )
            context.update(
                fellowship_activity_context(
                    self.request.user, self.request.GET.get("activity_page"), cumulative=True
                )
            )
            context["open_fellowship_gatherings"] = (
                Gathering.objects.filter(
                    fellowship__memberships__user=self.request.user,
                    status__in=[Gathering.Status.OPEN, Gathering.Status.SCHEDULING],
                )
                .filter(Q(gathering_day__isnull=True) | Q(gathering_day__gte=timezone.localdate()))
                .select_related("fellowship")
                .annotate(participant_count=Count("participations"))
                .order_by("gathering_day", "gathering_time")[:5]
            )
            if (
                self.request.user.is_staff
                and self.request.user.has_perm("profiles.change_rpgsystemsuggestion")
            ):
                context["pending_rpg_suggestions"] = (
                    RPGSystemSuggestion.objects.filter(status=RPGSystemSuggestion.Status.PENDING)
                    .select_related("submitted_by", "suggested_system")
                    .order_by("-created_at")[:5]
                )
        context["public_fellowships"] = Fellowship.objects.filter(is_public=True).prefetch_related("memberships")[:6]
        context["public_profiles"] = User.objects.filter(is_public=True).order_by("username")[:6]
        return context


class ImprintView(TemplateView):
    template_name = "base/imprint.html"


class PrivacyView(TemplateView):
    template_name = "base/privacy.html"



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
    return _render_error_page(
        "base/400.html", HttpResponseBadRequest, "<h1>Bad Request (400)</h1>"
    )


def server_error(request):
    return _render_error_page(
        "base/500.html", HttpResponseServerError, "<h1>Server Error (500)</h1>"
    )
