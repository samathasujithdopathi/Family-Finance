from django.contrib.auth.views import LogoutView
from django.urls import path

from .views import (
    HouseholdDetailView,
    MFAVerifyView,
    PasswordChangeView,
    SecureLoginView,
    dashboard,
    mfa_disable,
    mfa_setup,
    security_settings,
)

urlpatterns = [
    path("login/", SecureLoginView.as_view(), name="login"),
    path("mfa/verify/", MFAVerifyView.as_view(), name="mfa_verify"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("password/change/", PasswordChangeView.as_view(), name="password_change"),
    path("security/", security_settings, name="security_settings"),
    path("security/mfa/setup/", mfa_setup, name="mfa_setup"),
    path("security/mfa/disable/", mfa_disable, name="mfa_disable"),
    path("dashboard/", dashboard, name="dashboard"),
    path(
        "households/<int:household_id>/",
        HouseholdDetailView.as_view(),
        name="household_detail",
    ),
]
