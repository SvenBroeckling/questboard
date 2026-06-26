from django.contrib import messages
from django.db import IntegrityError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, UpdateView

from .forms import GatheringAdminForm, GatheringCreateForm, ParticipationForm
from .models import Gathering, NotificationEvent
from .services import notification_service


class GatheringCreateView(FormView):
    form_class = GatheringCreateForm
    template_name = "gatherings/gathering_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        gathering = form.save(commit=False)
        if self.request.user.is_authenticated:
            gathering.creator = self.request.user
            if self.request.user.discord_webhook:
                gathering.discord_webhook = self.request.user.discord_webhook
        gathering.save()
        if not self.request.user.is_authenticated:
            Gathering.remember_in_session(self.request, gathering)
        if gathering.post_to_discord:
            notification_service.announce_public_link(gathering, self.request)
        return redirect("gatherings:admin", admin_hash=gathering.admin_hash)


class GatheringAdminView(UpdateView):
    model = Gathering
    form_class = GatheringAdminForm
    slug_field = "admin_hash"
    slug_url_kwarg = "admin_hash"
    template_name = "gatherings/gathering_admin.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["public_link"] = self.object.full_public_url(self.request)
        context["admin_link"] = self.object.full_admin_url(self.request)
        return context

    def get_success_url(self):
        return reverse("gatherings:admin", kwargs={"admin_hash": self.object.admin_hash})

    def form_valid(self, form):
        messages.success(self.request, _("Gathering settings saved."))
        return super().form_valid(form)


class ParticipateView(FormView):
    form_class = ParticipationForm
    template_name = "gatherings/participate.html"

    def dispatch(self, request, *args, **kwargs):
        self.gathering = get_object_or_404(Gathering, public_hash=kwargs["public_hash"])
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["gathering"] = self.gathering
        context["participations"] = self.gathering.participations.all()
        return context

    def form_valid(self, form):
        if self.gathering.status != Gathering.Status.OPEN:
            form.add_error(None, _("This gathering is no longer open for participation."))
            return self.form_invalid(form)
        participation = form.save(commit=False)
        participation.gathering = self.gathering
        try:
            participation.save()
        except IntegrityError:
            form.add_error("nickname", _("This nickname is already signed up for this gathering."))
            return self.form_invalid(form)
        notification_service.notify(
            self.gathering,
            NotificationEvent.Event.PARTICIPANT_JOINED,
            request=self.request,
            participation=participation,
        )
        messages.success(self.request, _("You joined the gathering."))
        return redirect("gatherings:participate", public_hash=self.gathering.public_hash)

# Create your views here.
