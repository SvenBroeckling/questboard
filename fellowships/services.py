from django.core.paginator import Paginator
from django.urls import reverse

from mail_queue.mails import queue_mail, queue_mail_to_each

from .models import FellowshipActivity, FellowshipMembership

ACTIVITY_PAGE_SIZE = 5
# A shared link restores what the reader had already revealed, but only so far:
# one request should not have to render an entire account's history.
MAX_RESTORED_ACTIVITY_PAGES = 10


def _requested_page_number(value):
    """Page numbers arrive from the query string, so treat anything odd as page 1.

    ``Paginator.get_page`` sends both junk *and* negatives to the last page,
    which would make ``?activity_page=-2`` quietly load everything.
    """
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 1
    return max(number, 1)


def fellowship_activity_page(user, page_number):
    """One page of the activity from every Fellowship ``user`` belongs to."""
    activities = (
        FellowshipActivity.objects.filter(fellowship__memberships__user=user)
        .select_related("fellowship", "gathering__fellowship", "actor")
        .distinct()
        .order_by("-created_at", "-pk")
    )
    return Paginator(activities, ACTIVITY_PAGE_SIZE).get_page(page_number)


def fellowship_activity_context(user, page_number, *, cumulative):
    """Template context for the activity feed.

    A full page render is cumulative, so ``?activity_page=3`` restores every
    entry the reader had already revealed instead of only the third page. The
    HTMX fragment carries just the page it fetched, because the swap appends
    it to what is already on screen.

    An edited query string cannot raise: the number is normalised first, and
    ``get_page`` clamps anything past the end to the last real page.
    """
    requested = _requested_page_number(page_number)
    if cumulative:
        requested = min(requested, MAX_RESTORED_ACTIVITY_PAGES)
    page = fellowship_activity_page(user, requested)
    items = page.paginator.object_list[: page.number * ACTIVITY_PAGE_SIZE] if cumulative else page.object_list
    return {"fellowship_activity_page": page, "fellowship_activity_items": items}


def send_access_request_notification(access_request, request):
    """Tell every Fellowship admin that somebody asked to join."""
    fellowship = access_request.fellowship
    admins = [
        membership.user
        for membership in fellowship.memberships.filter(
            membership_type=FellowshipMembership.Type.ADMIN,
            user__email__gt="",
        ).select_related("user")
    ]
    if not admins:
        return 0

    context = {
        "fellowship": fellowship,
        "requester": access_request.user,
        "management_url": request.build_absolute_uri(reverse("fellowships:manage", kwargs={"pk": fellowship.pk})),
    }
    for admin in admins:
        queue_mail(
            "fellowship_access_request",
            admin.email,
            context=context,
            recipient=admin,
            user=access_request.user,
        )
    return len(admins)


def send_invitation_email(invitation, request):
    """Send one Fellowship invitation to its recipient address."""
    context = {
        "fellowship": invitation.fellowship,
        "invitation_url": request.build_absolute_uri(reverse("fellowships:accept", kwargs={"token": invitation.token})),
        "expires_at": invitation.expires_at,
    }
    return queue_mail_to_each(
        "fellowship_invitation",
        [invitation.email],
        context=context,
        user=invitation.invited_by,
    )
