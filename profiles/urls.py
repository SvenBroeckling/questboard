from django.urls import path

from . import views

app_name = "profiles"

urlpatterns = [
    path("", views.ProfiledetailView.as_view(), name="detail"),
    path("edit/", views.ProfileUpdateView.as_view(), name="edit"),
]
