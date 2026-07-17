from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

app_name = "profiles"

urlpatterns = [
    path("", views.ProfiledetailView.as_view(), name="detail"),
    path("edit/", views.ProfileUpdateView.as_view(), name="edit"),
    path("publish/", views.ProfilePublishView.as_view(), name="publish"),
    path("email/", views.EmailChangeView.as_view(), name="email_change"),
    path(
        "email/confirm/<uidb64>/<token>/<path:payload>/",
        views.EmailChangeConfirmView.as_view(),
        name="email_change_confirm",
    ),
    path(
        "password/",
        auth_views.PasswordChangeView.as_view(
            template_name="profiles/password_change_form.html",
            success_url=reverse_lazy("profiles:password_change_done"),
        ),
        name="password_change",
    ),
    path(
        "password/done/",
        auth_views.PasswordChangeDoneView.as_view(
            template_name="profiles/password_change_done.html",
        ),
        name="password_change_done",
    ),
    path("<str:username>/", views.PublicProfileDetailView.as_view(), name="public_detail"),
]
