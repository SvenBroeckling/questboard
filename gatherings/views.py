from django.contrib import messages
from django.db import IntegrityError
from django.db.models import Q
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

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["public_link"] = self.object.full_public_url(self.request)
        context["admin_link"] = self.object.full_admin_url(self.request)
        context["can_upload_image"] = self.request.user.is_authenticated
        return context

    def get_success_url(self):
        return reverse("gatherings:admin", kwargs={"admin_hash": self.object.admin_hash})

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        if request.POST.get("action") == "announce_discord":
            form = self.get_form()
            if not form.is_valid():
                return self.form_invalid(form)
            self.object = form.save()
            if not self.object.post_to_discord or not self.object.discord_webhook:
                messages.error(request, _("Enable Discord notifications and add a webhook before announcing."))
            else:
                notification_service.announce_public_link(self.object, request)
                messages.success(request, _("Gathering announced on Discord."))
            return redirect(self.get_success_url())
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        messages.success(self.request, _("Gathering settings saved."))
        return super().form_valid(form)


class ParticipateView(FormView):
    form_class = ParticipationForm
    template_name = "gatherings/participate.html"

    def dispatch(self, request, *args, **kwargs):
        self.gathering = get_object_or_404(Gathering, public_hash=kwargs["public_hash"])
        return super().dispatch(request, *args, **kwargs)

    def get_current_participation(self):
        filters = Q()
        if self.request.user.is_authenticated:
            filters |= Q(user=self.request.user)
        if self.request.session.session_key:
            filters |= Q(session_key=self.request.session.session_key)
        if not filters:
            return None
        return self.gathering.participations.filter(filters).first()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["gathering"] = self.gathering
        context["participations"] = self.gathering.participations.all()
        context["current_participation"] = self.get_current_participation()
        context["is_full"] = self.gathering.has_reached_maximum
        return context

    def post(self, request, *args, **kwargs):
        if request.POST.get("action") == "remove":
            participation = self.get_current_participation()
            if participation:
                nickname = participation.nickname
                participation.delete()
                participation.nickname = nickname
                notification_service.notify(
                    self.gathering,
                    NotificationEvent.Event.PARTICIPANT_LEFT,
                    request=request,
                    participation=participation,
                )
                messages.success(request, _("You left the gathering."))
            return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        if self.gathering.status != Gathering.Status.OPEN:
            form.add_error(None, _("This gathering is no longer open for participation."))
            return self.form_invalid(form)
        if self.get_current_participation():
            messages.info(self.request, _("You are already signed up for this gathering."))
            return redirect("gatherings:participate", public_hash=self.gathering.public_hash)
        if self.gathering.has_reached_maximum:
            form.add_error(None, _("This gathering is full."))
            return self.form_invalid(form)
        if not self.request.session.session_key:
            self.request.session.create()
        participation = form.save(commit=False)
        participation.gathering = self.gathering
        participation.session_key = self.request.session.session_key
        if self.request.user.is_authenticated:
            participation.user = self.request.user
        try:
            participation.save()
        except IntegrityError:
            form.add_error(None, _("You or this nickname are already signed up for this gathering."))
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
