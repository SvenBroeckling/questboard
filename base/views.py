from django.db.models import Q
from django.utils import timezone
from django.views.generic import TemplateView

from gatherings.models import Gathering
from fellowships.models import FellowshipActivity
from fellowships.models import Fellowship
from profiles.models import User


class LandingView(TemplateView):
    template_name = "base/landing.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.is_authenticated:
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
            context["fellowship_activities"] = (
                FellowshipActivity.objects.filter(fellowship__memberships__user=self.request.user)
                .select_related("fellowship", "gathering", "actor")
                .distinct()
                .order_by("-created_at")[:8]
            )
        context["public_fellowships"] = Fellowship.objects.filter(is_public=True).prefetch_related("memberships")[:6]
        context["public_profiles"] = User.objects.filter(is_public=True).order_by("username")[:6]
        return context


class ImprintView(TemplateView):
    template_name = "base/imprint.html"


class PrivacyView(TemplateView):
    template_name = "base/privacy.html"

# Create your views here.
