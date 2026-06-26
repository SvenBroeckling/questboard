from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import ngettext
from django.views.generic import TemplateView, UpdateView

from gatherings.models import Gathering

from .forms import ProfileForm


class ProfiledetailView(LoginRequiredMixin, TemplateView):
    template_name = "profiles/profile_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["gatherings"] = self.request.user.gatherings.order_by("-created_at")
        context["claimable_count"] = Gathering.claimable_for_session(self.request).count()
        return context

    def post(self, request, *args, **kwargs):
        claimed = Gathering.claim_for_user(request, request.user)
        messages.success(
            request,
            ngettext(
                "Claimed %(count)d gathering.",
                "Claimed %(count)d gatherings.",
                claimed,
            )
            % {"count": claimed},
        )
        return redirect("profiles:detail")


class ProfileUpdateView(LoginRequiredMixin, UpdateView):
    form_class = ProfileForm
    template_name = "profiles/profile_form.html"
    success_url = reverse_lazy("profiles:detail")

    def get_object(self, queryset=None):
        return self.request.user

# Create your views here.
