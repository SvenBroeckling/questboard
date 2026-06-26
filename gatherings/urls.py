from django.urls import path

from . import views

app_name = "gatherings"

urlpatterns = [
    path("new/", views.GatheringCreateView.as_view(), name="create"),
    path("created/<str:admin_hash>/", views.GatheringCreatedView.as_view(), name="created"),
    path("admin/<str:admin_hash>/", views.GatheringAdminView.as_view(), name="admin"),
    path("join/<str:public_hash>/", views.ParticipateView.as_view(), name="participate"),
]
