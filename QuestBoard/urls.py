from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from profiles.views import QuestBoardPasswordResetView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("i18n/", include("django.conf.urls.i18n")),
    path("", include("base.urls")),
    path("gatherings/", include("gatherings.urls")),
    path("fellowships/", include("fellowships.urls")),
    path("accounts/password_reset/", QuestBoardPasswordResetView.as_view(), name="password_reset"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("accounts/", include("profiles.registration_urls")),
    path("profile/", include("profiles.urls")),
]

handler400 = "base.views.bad_request"
handler500 = "base.views.server_error"

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
