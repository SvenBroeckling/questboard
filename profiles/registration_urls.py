from django.urls import path
from django.views.generic import TemplateView

from .registration import InvitationActivationView, InvitationRegistrationView

urlpatterns = [
    path(
        "activate/complete/",
        TemplateView.as_view(template_name="django_registration/activation_complete.html"),
        name="django_registration_activation_complete",
    ),
    path("activate/", InvitationActivationView.as_view(), name="django_registration_activate"),
    path("register/", InvitationRegistrationView.as_view(), name="django_registration_register"),
    path(
        "register/complete/",
        TemplateView.as_view(template_name="django_registration/registration_complete.html"),
        name="django_registration_complete",
    ),
    path(
        "register/closed/",
        TemplateView.as_view(template_name="django_registration/registration_closed.html"),
        name="django_registration_disallowed",
    ),
]
