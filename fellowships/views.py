from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, DetailView, ListView, View

from .forms import (
    EmailInvitationForm,
    FellowshipForm,
    FellowshipImageForm,
    FellowshipMembershipTypeForm,
    FellowshipVisibilityForm,
)
from .models import Fellowship, FellowshipAccessRequest, FellowshipActivity, FellowshipInvitation, FellowshipMembership


class FellowshipListView(LoginRequiredMixin, ListView):
    template_name = "fellowships/fellowship_list.html"
    context_object_name = "fellowships"

    def get_queryset(self):
        return Fellowship.objects.filter(memberships__user=self.request.user).distinct()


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

    def get_object(self, queryset=None):
        return super().get_object(queryset)

    def get_template_names(self):
        is_member = self.request.user.is_authenticated and FellowshipMembership.objects.filter(
            fellowship=self.object,
            user=self.request.user,
        ).exists()
        if not self.object.is_public and not is_member:
            return ["fellowships/fellowship_private.html"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        is_member = self.request.user.is_authenticated and FellowshipMembership.objects.filter(
            fellowship=self.object,
            user=self.request.user,
        ).exists()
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
        context["gatherings"] = self.object.gatherings.select_related("creator").annotate(
            participant_count=Count("participations")
        )
        context["activities"] = self.object.activities.select_related("actor", "gathering")[:10]
        context["is_admin"] = self.request.user.is_authenticated and FellowshipMembership.objects.filter(
            fellowship=self.object,
            user=self.request.user,
            membership_type=FellowshipMembership.Type.ADMIN,
        ).exists()
        if context["is_admin"]:
            context["pending_access_request_count"] = self.object.access_requests.filter(
                status=FellowshipAccessRequest.Status.PENDING
            ).count()
        context["can_create_gathering"] = self.request.user.is_authenticated and FellowshipMembership.objects.filter(
            fellowship=self.object,
            user=self.request.user,
            membership_type__in=[FellowshipMembership.Type.ADMIN, FellowshipMembership.Type.GM],
        ).exists()
        return context


class FellowshipAccessRequestView(LoginRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        self.fellowship = get_object_or_404(Fellowship, slug=kwargs["slug"])
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        if self.fellowship.is_public or FellowshipMembership.objects.filter(
            fellowship=self.fellowship,
            user=request.user,
        ).exists():
            return redirect(self.fellowship)
        access_request = FellowshipAccessRequest.objects.filter(
            fellowship=self.fellowship,
            user=request.user,
        ).first()
        return self.render_confirm(access_request)

    def post(self, request, *args, **kwargs):
        if self.fellowship.is_public or FellowshipMembership.objects.filter(
            fellowship=self.fellowship,
            user=request.user,
        ).exists():
            return redirect(self.fellowship)
        if self.fellowship.is_closed:
            messages.error(request, _("This Fellowship is closed."))
            return redirect(self.fellowship)
        access_request, created = FellowshipAccessRequest.objects.get_or_create(
            fellowship=self.fellowship,
            user=request.user,
        )
        if created:
            self.notify_admins(access_request)
            messages.success(request, _("Your access request has been sent."))
        return redirect(self.fellowship)

    def render_confirm(self, access_request):
        from django.shortcuts import render

        return render(
            self.request,
            "fellowships/access_request_confirm.html",
            {"fellowship": self.fellowship, "access_request": access_request},
        )

    def notify_admins(self, access_request):
        recipients = list(
            self.fellowship.memberships.filter(
                membership_type=FellowshipMembership.Type.ADMIN,
                user__email__gt="",
            ).values_list("user__email", flat=True)
        )
        if not recipients:
            return
        management_url = self.request.build_absolute_uri(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk})
        )
        context = {
            "fellowship": self.fellowship,
            "requester": access_request.user,
            "management_url": management_url,
        }
        email = EmailMultiAlternatives(
            render_to_string("fellowships/email/access_request_subject.txt", context).strip(),
            render_to_string("fellowships/email/access_request.txt", context),
            settings.DEFAULT_FROM_EMAIL,
            recipients,
        )
        email.attach_alternative(
            render_to_string("fellowships/email/access_request.html", context),
            "text/html",
        )
        email.send(fail_silently=True)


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
                _("Access request approved.") if access_request.status == FellowshipAccessRequest.Status.APPROVED else _("Access request rejected."),
            )
            return redirect("fellowships:manage", pk=self.object.pk)
        if action == "remove_member":
            membership = get_object_or_404(self.object.memberships, pk=request.POST.get("membership_id"))
            if membership.is_admin and not self.object.memberships.exclude(pk=membership.pk).filter(
                membership_type=FellowshipMembership.Type.ADMIN
            ).exists():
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
            if previous_type == FellowshipMembership.Type.ADMIN and new_type != FellowshipMembership.Type.ADMIN and not self.object.memberships.exclude(
                pk=membership.pk
            ).filter(membership_type=FellowshipMembership.Type.ADMIN).exists():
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
        invitation = form.save(commit=False)
        invitation.fellowship = self.object
        invitation.invited_by = self.request.user
        invitation.save()
        self.object.record_activity(
            FellowshipActivity.Event.INVITATION_CREATED,
            actor=self.request.user,
            payload={"email": invitation.email},
        )
        invitation_url = self.request.build_absolute_uri(
            reverse("fellowships:accept", kwargs={"token": invitation.token})
        )
        context = {"fellowship": self.object, "invitation_url": invitation_url, "expires_at": invitation.expires_at}
        email = EmailMultiAlternatives(
            render_to_string("fellowships/email/invitation_subject.txt", context).strip(),
            render_to_string("fellowships/email/invitation.txt", context),
            settings.DEFAULT_FROM_EMAIL,
            [invitation.email],
        )
        email.attach_alternative(render_to_string("fellowships/email/invitation.html", context), "text/html")
        email.send(fail_silently=True)
        messages.success(self.request, _("Email invitation sent."))
        return redirect("fellowships:manage", pk=self.object.pk)

    def create_link_invitation(self):
        invitation = FellowshipInvitation.objects.create(fellowship=self.object, invited_by=self.request.user)
        self.object.record_activity(FellowshipActivity.Event.INVITATION_CREATED, actor=self.request.user)
        messages.success(self.request, _("Shareable invitation link created."))
        return redirect("fellowships:manage", pk=self.object.pk)


class FellowshipInvitationAcceptView(View):
    def dispatch(self, request, *args, **kwargs):
        self.invitation = get_object_or_404(FellowshipInvitation.objects.select_related("fellowship"), token=kwargs["token"])
        if not request.user.is_authenticated:
            return redirect(f"{reverse('django_registration_register')}?invitation={self.invitation.token}")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        if not self.invitation.can_be_accepted_by(request.user):
            messages.error(request, _("This invitation is no longer valid."))
            return redirect("fellowships:list")
        if self.invitation.email and self.invitation.email.casefold() != request.user.email.casefold():
            messages.error(request, _("This invitation was sent to a different email address."))
            return redirect("fellowships:list")
        return self.render_confirm()

    def post(self, request, *args, **kwargs):
        if not self.invitation.can_be_accepted_by(request.user):
            messages.error(request, _("This invitation is no longer valid."))
            return redirect("fellowships:list")
        if self.invitation.email and self.invitation.email.casefold() != request.user.email.casefold():
            messages.error(request, _("This invitation was sent to a different email address."))
            return redirect("fellowships:list")
        fellowship, created = self.invitation.accept_for_user(request.user)
        if not fellowship:
            messages.error(request, _("This invitation is no longer valid."))
            return redirect("fellowships:list")
        messages.success(request, _("You joined %(fellowship)s.") % {"fellowship": fellowship.name})
        return redirect(fellowship)

    def render_confirm(self):
        from django.shortcuts import render

        return render(self.request, "fellowships/invitation_confirm.html", {"invitation": self.invitation})
