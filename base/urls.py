from django.urls import path

from . import views

app_name = "base"

urlpatterns = [
    path("", views.LandingView.as_view(), name="landing"),
    path("imprint/", views.ImprintView.as_view(), name="imprint"),
    path("privacy/", views.PrivacyView.as_view(), name="privacy"),
    path("500/", views.ServerErrorTestView.as_view(), name="server_error_test"),
]
