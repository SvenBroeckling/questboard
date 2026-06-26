from django.views.generic import TemplateView


class LandingView(TemplateView):
    template_name = "base/landing.html"


class ImprintView(TemplateView):
    template_name = "base/imprint.html"


class PrivacyView(TemplateView):
    template_name = "base/privacy.html"

# Create your views here.
