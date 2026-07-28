from django.db.models import Q
from django.utils import timezone

from gatherings.models import Gathering


def user_navigation(request):
    """Provide the signed-in user's most useful destinations in the main menu."""
    if not request.user.is_authenticated:
        return {}

    return {
        "user_menu_gatherings": (
            Gathering.objects.filter(
                (
                    Q(
                        creator=request.user,
                        status__in=[Gathering.Status.OPEN, Gathering.Status.SCHEDULING],
                    )
                    | Q(
                        participations__user=request.user,
                        status__in=[Gathering.Status.OPEN, Gathering.Status.SCHEDULING],
                    )
                    | Q(
                        fellowship__memberships__user=request.user,
                        status__in=[Gathering.Status.OPEN, Gathering.Status.SCHEDULING],
                    )
                )
                & (Q(gathering_day__isnull=True) | Q(gathering_day__gte=timezone.localdate()))
                | (
                    (Q(creator=request.user) | Q(participations__user=request.user))
                    & Q(status=Gathering.Status.CONFIRMED, gathering_day__gte=timezone.localdate())
                )
            )
            .select_related("fellowship")
            .distinct()
            .order_by("gathering_day", "gathering_time", "created_at")[:3]
        ),
        "user_menu_fellowships": request.user.fellowship_memberships.select_related("fellowship")[:3],
    }
