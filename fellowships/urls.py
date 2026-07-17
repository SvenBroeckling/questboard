from django.urls import path

from . import views

app_name = "fellowships"

urlpatterns = [
    path("", views.FellowshipListView.as_view(), name="list"),
    path("new/", views.FellowshipCreateView.as_view(), name="create"),
    path("invite/<str:token>/", views.FellowshipInvitationAcceptView.as_view(), name="accept"),
    path("<slug:slug>/", views.FellowshipDetailView.as_view(), name="detail"),
    path("<int:pk>/manage/", views.FellowshipManageView.as_view(), name="manage"),
]
