from django.contrib import messages
from django.contrib.auth import login
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django_registration.backends.activation.views import ActivationView, RegistrationView

from fellowships.models import FellowshipInvitation

from .forms import QuestBoardRegistrationForm


class InvitationRegistrationView(RegistrationView):
    form_class = QuestBoardRegistrationForm

    def dispatch(self, request, *args, **kwargs):
        self.invitation = None
        token = request.GET.get("invitation")
        if token:
            self.invitation = FellowshipInvitation.objects.select_related("fellowship").filter(token=token).first()
            if not self.invitation or not self.invitation.is_valid or self.invitation.registration_user_id:
                messages.error(request, _("This invitation is no longer valid."))
                return redirect("base:landing")
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["invitation"] = self.invitation
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["invitation"] = self.invitation
        return context

    def form_valid(self, form):
        if not self.invitation:
            return super().form_valid(form)
        with transaction.atomic():
            self.invitation = FellowshipInvitation.objects.select_for_update().select_related("fellowship").get(pk=self.invitation.pk)
            if not self.invitation.is_valid or self.invitation.registration_user_id:
                form.add_error(None, _("This invitation is no longer valid."))
                return self.form_invalid(form)
            return super().form_valid(form)

    def create_inactive_user(self, form):
        user = form.save(commit=False)
        user.is_active = False
        user.save()
        if self.invitation:
            self.invitation.registration_user = user
            self.invitation.save(update_fields=["registration_user"])
        self.send_activation_email(user)
        return user


class InvitationActivationView(ActivationView):
    def activate(self, form):
        user = super().activate(form)
        self.fellowship = None
        invitation = FellowshipInvitation.objects.filter(registration_user=user).first()
        if invitation:
            self.fellowship, membership_created = invitation.accept_for_user(user)
            if self.fellowship:
                messages.success(
                    self.request,
                    _("Your account is active and you joined %(fellowship)s.") % {"fellowship": self.fellowship.name},
                )
            else:
                messages.error(self.request, _("Your account is active, but the Fellowship invitation is no longer valid."))
        login(self.request, user)
        return user

    def get_success_url(self, user=None):
        if self.fellowship:
            return self.fellowship.get_absolute_url()
        return reverse_lazy("django_registration_activation_complete")
