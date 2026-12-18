from django.contrib.auth.views import LogoutView
from django.urls import path

from .views import (
    HouseholdDetailView,
    PasswordChangeView,
    SecureLoginView,
    dashboard,
)

urlpatterns = [
    path("login/", SecureLoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("password/change/", PasswordChangeView.as_view(), name="password_change"),
    path("dashboard/", dashboard, name="dashboard"),
    path(
        "households/<int:household_id>/",
        HouseholdDetailView.as_view(),
        name="household_detail",
    ),
]
