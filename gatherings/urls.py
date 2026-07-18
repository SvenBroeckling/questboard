from django.urls import path

from . import views

app_name = "gatherings"

urlpatterns = [
    path("new/", views.GatheringCreateView.as_view(), name="create"),
    path("schedule/", views.SchedulingGatheringCreateView.as_view(), name="schedule_create"),
    path("admin/<str:admin_hash>/", views.GatheringAdminView.as_view(), name="admin"),
    path("calendar/<str:public_hash>/", views.GatheringCalendarView.as_view(), name="calendar"),
    path("join/<str:public_hash>/", views.ParticipateView.as_view(), name="participate"),
]
