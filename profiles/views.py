from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import PasswordResetView, redirect_to_login
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Case, Count, Exists, F, IntegerField, OuterRef, Q, Value, When
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
# gettext_now resolves immediately: these strings go into HTMX fragment
# context, which is rendered before a lazy proxy would be evaluated.
from django.utils.translation import gettext as gettext_now
from django.utils.translation import gettext_lazy as _, ngettext
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import FormView, TemplateView, UpdateView, View

from gatherings.models import Gathering
from fellowships.services import fellowship_activity_context
from rpgs.models import RPGAlias, RPGSystem

from .forms import EmailChangeForm, ProfileForm
from .models import RPGSystemSuggestion, User, UserRPGPreference
from .services import create_private_rpg_suggestion, notify_staff_of_rpg_suggestion
from .tokens import email_change_token_generator


class QuestBoardPasswordResetView(PasswordResetView):
    email_template_name = "registration/password_reset_email.txt"
    html_email_template_name = "registration/password_reset_email.html"


def visible_rpg_preferences(user, *, owner_private=False):
    """Preferences safe for a public profile, or additionally the owner's drafts."""
    systems = Q(rpg_system__is_active=True)
    if owner_private:
        systems |= Q(
            rpg_system__pending_suggestions__submitted_by=user,
            rpg_system__pending_suggestions__status="pending",
        )
    return user.rpg_preferences.filter(systems).select_related("rpg_system").distinct()


def visible_rpg_systems(user, *, category):
    """The active catalog plus private pending drafts belonging to this user."""
    return RPGSystem.objects.filter(
        Q(is_active=True)
        | Q(
            pending_suggestions__submitted_by=user,
            pending_suggestions__status="pending",
            pending_suggestions__category=category,
        )
    ).distinct()


def build_rpg_preference_groups(user, *, owner_private=False):
    """Return every preference category and the user's systems in display order."""
    preferences = list(
        visible_rpg_preferences(user, owner_private=owner_private).order_by(
            "category",
            "-rpg_system__popularity_index",
            F("rpg_system__curated_rank").asc(nulls_last=True),
            "rpg_system__name",
        )
    )
    by_category = {category: [] for category, _label in UserRPGPreference.Category.choices}
    for preference in preferences:
        by_category[preference.category].append(preference)
    return [
        {"category": category, "label": label, "preferences": by_category[category]}
        for category, label in UserRPGPreference.Category.choices
    ]


def _preference_category(value):
    return value if value in UserRPGPreference.Category.values else None


def _preference_category_label(category):
    return UserRPGPreference.Category(category).label if category else ""


def _category_context(user, category, **extra):
    preferences = (
        visible_rpg_preferences(user, owner_private=True).filter(category=category)
        .order_by(
            "-rpg_system__popularity_index",
            F("rpg_system__curated_rank").asc(nulls_last=True),
            "rpg_system__name",
        )
    )
    return {
        "category": category,
        "category_label": _preference_category_label(category),
        "preferences": preferences,
        **extra,
    }


def _is_htmx(request):
    return bool(getattr(request, "htmx", False))


def _rpg_endpoint_login_response(request):
    if request.user.is_authenticated:
        return None
    login_response = redirect_to_login(request.get_full_path())
    if not _is_htmx(request):
        return login_response
    response = HttpResponse()
    response["HX-Redirect"] = login_response["Location"]
    return response


class ProfileDetailView(LoginRequiredMixin, TemplateView):
    template_name = "profiles/profile_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        own_gatherings = Gathering.objects.filter(
            Q(creator=self.request.user) | Q(participations__user=self.request.user)
        ).distinct()
        today = timezone.localdate()
        context["gatherings"] = own_gatherings.filter(
            Q(gathering_day__isnull=True) | Q(gathering_day__gte=today)
        ).order_by("-created_at")
        context["past_gatherings"] = own_gatherings.filter(gathering_day__lt=today).order_by(
            "-gathering_day", "-gathering_time"
        )
        context["claimable_count"] = Gathering.claimable_for_session(self.request).count()
        # Expanded panels and pagination live in the query string so the page
        # can be linked, reloaded and navigated back to in the state it was in.
        context["show_past_gatherings"] = self.request.GET.get("past") == "1"
        context.update(
            fellowship_activity_context(
                self.request.user, self.request.GET.get("activity_page"), cumulative=True
            )
        )
        context["fellowship_memberships"] = self.request.user.fellowship_memberships.select_related(
            "fellowship"
        ).annotate(
            own_availability_count=Count(
                "fellowship__availabilities",
                filter=Q(
                    fellowship__availabilities__user=self.request.user,
                    fellowship__availabilities__date__gte=timezone.localdate(),
                ),
                distinct=True,
            ),
        )
        context["rpg_preference_groups"] = build_rpg_preference_groups(self.request.user, owner_private=True)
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


class FellowshipActivityView(LoginRequiredMixin, TemplateView):
    template_name = "profiles/partials/fellowship_activity_feed.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            fellowship_activity_context(
                self.request.user, self.request.GET.get("page"), cumulative=False
            )
        )
        context["activity_fragment"] = _is_htmx(self.request)
        return context


class ProfileUpdateView(LoginRequiredMixin, UpdateView):
    form_class = ProfileForm
    template_name = "profiles/profile_form.html"
    success_url = reverse_lazy("profiles:detail")

    def get_object(self, queryset=None):
        return self.request.user

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["rpg_preference_groups"] = build_rpg_preference_groups(self.request.user, owner_private=True)
        return context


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
        context["rpg_preference_groups"] = build_rpg_preference_groups(self.profile_user, owner_private=False)
        return context


@require_GET
def rpg_system_search(request):
    login_response = _rpg_endpoint_login_response(request)
    if login_response:
        return login_response

    query = request.GET.get("q", "").strip()[:200]
    category = _preference_category(request.GET.get("category", ""))
    context = {
        "category": category or request.GET.get("category", ""),
        "category_label": _preference_category_label(category),
        "preferences": [],
        "search_results": RPGSystem.objects.none(),
        "query": query,
        "error": None,
    }
    if category is None:
        context["error"] = gettext_now("Select a valid preference category.")
        return render(request, "profiles/partials/rpg_search_results.html", context)

    selected_ids = request.user.rpg_preferences.filter(category=category).values("rpg_system_id")
    systems = visible_rpg_systems(request.user, category=category).exclude(pk__in=selected_ids)
    if query:
        alias_matches = RPGAlias.objects.filter(system_id=OuterRef("pk"), name__icontains=query)
        alias_exact = RPGAlias.objects.filter(system_id=OuterRef("pk"), name__iexact=query)
        alias_prefix = RPGAlias.objects.filter(system_id=OuterRef("pk"), name__istartswith=query)
        systems = systems.annotate(
            alias_matches=Exists(alias_matches),
            alias_exact=Exists(alias_exact),
            alias_prefix=Exists(alias_prefix),
        )
        matches = (
            Q(name__icontains=query)
            | Q(original_name__icontains=query)
            | Q(alias_matches=True)
        )
        systems = systems.filter(matches).annotate(
            search_rank=Case(
                When(
                    Q(name__iexact=query)
                    | Q(original_name__iexact=query)
                    | Q(alias_exact=True),
                    then=Value(0),
                ),
                When(
                    Q(name__istartswith=query)
                    | Q(original_name__istartswith=query)
                    | Q(alias_prefix=True),
                    then=Value(1),
                ),
                default=Value(2),
                output_field=IntegerField(),
            )
        ).order_by(
            "search_rank",
            "-popularity_index",
            F("curated_rank").asc(nulls_last=True),
            "name",
        )
    else:
        systems = systems.order_by(
            "-popularity_index",
            F("curated_rank").asc(nulls_last=True),
            "name",
        )
    context["search_results"] = (
        systems.select_related("parent")
        .prefetch_related("genres", "language_availability__language")
        [:20]
    )
    return render(request, "profiles/partials/rpg_search_results.html", context)


@require_POST
def rpg_preference_update(request):
    login_response = _rpg_endpoint_login_response(request)
    if login_response:
        return login_response

    category = _preference_category(request.POST.get("category", ""))
    action = request.POST.get("action", "")
    if category is None or action not in {"add", "remove"}:
        context = _category_context(
            request.user,
            category,
            error=gettext_now("The preference request is invalid."),
            success=None,
        )
        return render(request, "profiles/partials/rpg_preference_category.html", context)

    try:
        system_id = int(request.POST.get("system_id", ""))
    except (TypeError, ValueError):
        system_id = None
    if system_id is None or not 0 < system_id <= 9223372036854775807:
        context = _category_context(
            request.user,
            category,
            error=gettext_now("Select a valid RPG system."),
            success=None,
        )
        return render(request, "profiles/partials/rpg_preference_category.html", context)

    system = get_object_or_404(RPGSystem, pk=system_id)
    if action == "add":
        can_select_private_draft = RPGSystemSuggestion.objects.filter(
            suggested_system=system,
            submitted_by=request.user,
            category=category,
            status=RPGSystemSuggestion.Status.PENDING,
        ).exists()
        if not system.is_active and not can_select_private_draft:
            context = _category_context(
                request.user,
                category,
                error=gettext_now("This RPG system is not available for new preferences."),
                success=None,
            )
            return render(request, "profiles/partials/rpg_preference_category.html", context)
        UserRPGPreference.objects.get_or_create(
            user=request.user,
            rpg_system=system,
            category=category,
        )
        success = gettext_now("RPG preference added.")
    else:
        request.user.rpg_preferences.filter(rpg_system=system, category=category).delete()
        success = gettext_now("RPG preference removed.")

    if not _is_htmx(request):
        return redirect("profiles:edit")
    return render(
        request,
        "profiles/partials/rpg_preference_category.html",
        _category_context(request.user, category, error=None, success=success),
    )


@require_POST
def rpg_system_suggest(request):
    login_response = _rpg_endpoint_login_response(request)
    if login_response:
        return login_response

    category = _preference_category(request.POST.get("category", ""))
    context = {
        "suggested_name": request.POST.get("suggested_name", ""),
        "reference_url": request.POST.get("reference_url", "").strip(),
        "notes": request.POST.get("notes", "").strip(),
        "category": category or request.POST.get("category", ""),
        "error": None,
        "success": None,
    }
    try:
        suggestion = create_private_rpg_suggestion(
            user=request.user, name=context["suggested_name"], category=category,
            reference_url=context["reference_url"], notes=context["notes"],
        )
    except ValidationError as exc:
        context["error"] = " ".join(exc.messages)
        if _is_htmx(request):
            context["rpg_preference_groups"] = build_rpg_preference_groups(
                request.user, owner_private=True
            )
            return render(request, "profiles/partials/rpg_preference_editor.html", context)
        return render(request, "profiles/partials/rpg_suggestion_form.html", context)
    transaction.on_commit(lambda: notify_staff_of_rpg_suggestion(suggestion=suggestion, request=request))
    if not _is_htmx(request):
        return redirect("profiles:edit")
    context.update(
        suggested_name="",
        reference_url="",
        notes="",
        category="",
        success=gettext_now("Thank you. Your RPG system suggestion was submitted for review."),
        rpg_preference_groups=build_rpg_preference_groups(request.user, owner_private=True),
    )
    return render(request, "profiles/partials/rpg_preference_editor.html", context)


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
