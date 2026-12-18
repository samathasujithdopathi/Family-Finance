from decimal import Decimal

from django.contrib.auth import login as auth_login
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView
from django.contrib.auth.views import PasswordChangeView as DjangoPasswordChangeView
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View

from core.access import get_active_membership, require_household
from core.models import HouseholdMembership
from expenses.models import ExpenseEntry
from income.models import IncomeEntry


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


@login_required
def dashboard(request):
    membership = get_active_membership(request.user)
    if membership.must_change_password:
        return redirect("password_change")

    month = request.GET.get("month")
    today = timezone.localdate()
    if month:
        try:
            year, month_number = (int(value) for value in month.split("-", 1))
        except (TypeError, ValueError):
            year, month_number = today.year, today.month
    else:
        year, month_number = today.year, today.month

    income = IncomeEntry.objects.filter(
        household=membership.household,
        is_void=False,
        transaction_date__year=year,
        transaction_date__month=month_number,
    )
    expenses = ExpenseEntry.objects.filter(
        household=membership.household,
        is_void=False,
        transaction_date__year=year,
        transaction_date__month=month_number,
    )
    total_income = income.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    total_expenses = expenses.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    return render(
        request,
        "accounts/dashboard.html",
        {
            "membership": membership,
            "household": membership.household,
            "selected_month": f"{year:04d}-{month_number:02d}",
            "total_income": total_income,
            "total_expenses": total_expenses,
            "net_cash_flow": total_income - total_expenses,
            "income_breakdown": income.values(
                "category__name"
            ).annotate(total=Sum("amount")).order_by("-total"),
            "expense_breakdown": expenses.values(
                "category__name"
            ).annotate(total=Sum("amount")).order_by("-total"),
            "recent_income": income.select_related("category", "account")[:5],
            "recent_expenses": expenses.select_related("category", "account")[:5],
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
