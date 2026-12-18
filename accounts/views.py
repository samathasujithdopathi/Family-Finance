from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView
from django.contrib.auth.views import PasswordChangeView as DjangoPasswordChangeView
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views import View

from core.access import (
    get_active_membership,
    household_member_required,
    require_household,
)
from core.dates import resolve_selected_month
from core.models import HouseholdMembership
from finance_accounts.services import get_monthly_cashflow_summary


class SecureLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def form_valid(self, form):
        user = form.get_user()
        try:
            membership = get_active_membership(user)
        except (HouseholdMembership.DoesNotExist, PermissionDenied):
            return self.form_invalid(form)

        auth_login(self.request, user)
        if membership.must_change_password:
            return redirect("password_change")
        return redirect("dashboard")

    def form_invalid(self, form):
        form.add_error(None, "Unable to log in with those credentials.")
        return super().form_invalid(form)


class PasswordChangeView(LoginRequiredMixin, DjangoPasswordChangeView):
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("dashboard")

    def dispatch(self, request, *args, **kwargs):
        get_active_membership(request.user)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        membership = get_active_membership(self.request.user)
        membership.must_change_password = False
        membership.save(update_fields=["must_change_password"])
        update_session_auth_hash(self.request, self.request.user)
        return response


@household_member_required
def dashboard(request):
    membership = request.household_membership
    year, month_number, was_invalid = resolve_selected_month(request.GET.get("month"))
    if was_invalid:
        messages.warning(
            request,
            "Invalid month format; showing the current month instead.",
        )

    summary = get_monthly_cashflow_summary(membership.household, year, month_number)
    return render(
        request,
        "accounts/dashboard.html",
        {
            "membership": membership,
            "household": membership.household,
            "summary": summary,
            "selected_month": summary.selected_month,
            "total_income": summary.total_income,
            "total_expenses": summary.total_expenses,
            "net_cash_flow": summary.net_cash_flow,
            "active_tracked_cash": summary.active_tracked_cash,
            "income_breakdown": summary.income_breakdown,
            "expense_breakdown": summary.expense_breakdown,
            "recent_income": summary.recent_income,
            "recent_expenses": summary.recent_expenses,
        },
    )


class HouseholdDetailView(LoginRequiredMixin, View):
    def get(self, request, household_id):
        membership = require_household(request.user, household_id)
        return render(
            request,
            "accounts/household_detail.html",
            {"membership": membership, "household": membership.household},
        )
