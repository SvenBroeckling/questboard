from django.urls import path, re_path

from gatherings.views import FellowshipGatheringView

from . import views

app_name = "fellowships"

urlpatterns = [
    path("new/", views.FellowshipCreateView.as_view(), name="create"),
    path("invite/<str:token>/", views.FellowshipInvitationAcceptView.as_view(), name="accept"),
    path("<slug:slug>/join/", views.FellowshipJoinView.as_view(), name="join"),
    path("<slug:slug>/request-access/", views.FellowshipAccessRequestView.as_view(), name="request_access"),
    path("<slug:slug>/calendar/", views.FellowshipCalendarView.as_view(), name="calendar"),
    path(
        "<slug:slug>/calendar/fixed-gathering/",
        views.FixedFellowshipGatheringCreateView.as_view(),
        name="fixed_gathering_create",
    ),
    path(
        "<slug:slug>/availability/toggle/", views.FellowshipAvailabilityToggleView.as_view(), name="availability_toggle"
    ),
    path("<slug:slug>/invite/", views.FellowshipInviteView.as_view(), name="invite"),
    path("<slug:slug>/invite/link/", views.FellowshipShareLinkView.as_view(), name="invite_link"),
    path("<slug:slug>/", views.FellowshipDetailView.as_view(), name="detail"),
    path("<int:pk>/manage/", views.FellowshipManageView.as_view(), name="manage"),
    # The page of a Fellowship gathering. The public hash is long, so it never collides with the
    # fixed paths above.
    re_path(r"^(?P<slug>[-\w]+)/(?P<public_hash>[-\w]{32,})/$", FellowshipGatheringView.as_view(), name="gathering"),
]
