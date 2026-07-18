from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import PasswordResetView
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.utils.translation import gettext_lazy as _, ngettext
from django.views.generic import FormView, TemplateView, UpdateView, View

from gatherings.models import Gathering
from fellowships.models import FellowshipActivity

from .forms import EmailChangeForm, ProfileForm
from .models import User
from .tokens import email_change_token_generator


class QuestBoardPasswordResetView(PasswordResetView):
    email_template_name = "registration/password_reset_email.txt"
    html_email_template_name = "registration/password_reset_email.html"


class ProfiledetailView(LoginRequiredMixin, TemplateView):
    template_name = "profiles/profile_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["gatherings"] = (
            Gathering.objects.filter(Q(creator=self.request.user) | Q(participations__user=self.request.user))
            .distinct()
            .order_by("-created_at")
        )
        context["claimable_count"] = Gathering.claimable_for_session(self.request).count()
        context["fellowship_activities"] = (
            FellowshipActivity.objects.filter(fellowship__memberships__user=self.request.user)
            .select_related("fellowship", "gathering", "actor")
            .distinct()
            .order_by("-created_at")[:10]
        )
        context["fellowship_memberships"] = self.request.user.fellowship_memberships.select_related(
            "fellowship"
        )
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


class ProfilePublishView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        request.user.is_public = True
        request.user.save(update_fields=["is_public"])
        return redirect(request.user.public_url())


class PublicProfileDetailView(TemplateView):
    template_name = "profiles/public_profile_detail.html"

    def dispatch(self, request, *args, **kwargs):
        self.profile_user = User.objects.filter(username=kwargs["username"], is_public=True).first()
        if not self.profile_user:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["profile_user"] = self.profile_user
        return context


class EmailChangeView(LoginRequiredMixin, FormView):
    form_class = EmailChangeForm
    template_name = "profiles/email_change_form.html"
    success_url = reverse_lazy("profiles:detail")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        user = self.request.user
        new_email = form.cleaned_data["email"]
        payload = signing.dumps(
            {"user_pk": user.pk, "email": new_email},
            salt="profiles.email_change",
        )
        uid = urlsafe_base64_encode(str(user.pk).encode())
        token = email_change_token_generator.make_token(user)
        confirmation_url = self.request.build_absolute_uri(
            reverse(
                "profiles:email_change_confirm",
                kwargs={"uidb64": uid, "token": token, "payload": payload},
            )
        )
        context = {
            "user": user,
            "new_email": new_email,
            "confirmation_url": confirmation_url,
            "expiration_days": settings.ACCOUNT_ACTIVATION_DAYS,
        }
        email = EmailMultiAlternatives(
            render_to_string("profiles/email_change_subject.txt", context).strip(),
            render_to_string("profiles/email_change_body.txt", context),
            settings.DEFAULT_FROM_EMAIL,
            [new_email],
        )
        email.attach_alternative(render_to_string("profiles/email_change_body.html", context), "text/html")
        email.send()
        messages.success(
            self.request,
            _("Check your new email address for the confirmation link."),
        )
        return super().form_valid(form)


class EmailChangeConfirmView(View):
    def get(self, request, uidb64, token, payload):
        try:
            user_pk = force_str(urlsafe_base64_decode(uidb64))
            signed_data = signing.loads(
                payload,
                salt="profiles.email_change",
                max_age=settings.ACCOUNT_ACTIVATION_DAYS * 24 * 60 * 60,
            )
        except (signing.BadSignature, UnicodeDecodeError, ValueError):
            raise Http404(_("Invalid email change link."))

        if str(signed_data.get("user_pk")) != str(user_pk):
            raise Http404(_("Invalid email change link."))

        try:
            user = User.objects.get(pk=user_pk)
        except User.DoesNotExist:
            raise Http404(_("Invalid email change link."))

        if not email_change_token_generator.check_token(user, token):
            raise Http404(_("Invalid email change link."))

        new_email = signed_data["email"]
        if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
            messages.error(request, _("That email address is already in use."))
            return redirect("profiles:detail")

        user.email = new_email
        user.save(update_fields=["email"])
        messages.success(request, _("Your email address has been changed."))
        return redirect("profiles:detail")
