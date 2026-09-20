from django.urls import reverse

from base.mail import send_templated_mail

from .models import FellowshipMembership


def send_access_request_notification(access_request, request):
    """Tell every Fellowship admin that somebody asked to join."""
    fellowship = access_request.fellowship
    recipients = list(
        fellowship.memberships.filter(
            membership_type=FellowshipMembership.Type.ADMIN,
            user__email__gt="",
        ).values_list("user__email", flat=True)
    )
    if not recipients:
        return 0

    context = {
        "fellowship": fellowship,
        "requester": access_request.user,
        "management_url": request.build_absolute_uri(
            reverse("fellowships:manage", kwargs={"pk": fellowship.pk})
        ),
    }
    return send_templated_mail(
        "fellowships/email/access_request",
        context,
        recipients,
        fail_silently=True,
    )


def send_invitation_email(invitation, request):
    """Send one Fellowship invitation to its recipient address."""
    context = {
        "fellowship": invitation.fellowship,
        "invitation_url": request.build_absolute_uri(
            reverse("fellowships:accept", kwargs={"token": invitation.token})
        ),
        "expires_at": invitation.expires_at,
    }
    return send_templated_mail(
        "fellowships/email/invitation",
        context,
        [invitation.email],
        fail_silently=True,
    )
