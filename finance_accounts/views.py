from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from core.access import get_active_membership

from .forms import CategoryForm, FinancialAccountForm
from .models import Category, FinancialAccount
from .services import ensure_default_categories


@login_required
def accounts(request):
    membership = get_active_membership(request.user)
    ensure_default_categories(membership.household)
    records = FinancialAccount.objects.filter(household=membership.household)
    return render(request, "finance/accounts.html", {"accounts": records})


@login_required
@transaction.atomic
def account_edit(request, pk=None):
    membership = get_active_membership(request.user)
    record = None
    if pk:
        record = get_object_or_404(
            FinancialAccount,
            pk=pk,
            household=membership.household,
        )
    form = FinancialAccountForm(request.POST or None, instance=record)
    if request.method == "POST" and form.is_valid():
        account = form.save(commit=False)
        account.household = membership.household
        account.created_by = record.created_by if record else request.user
        account.save()
        return redirect("finance_accounts")
    return render(request, "finance/account_form.html", {"form": form})


@login_required
def categories(request):
    membership = get_active_membership(request.user)
    ensure_default_categories(membership.household)
    records = Category.objects.filter(household=membership.household)
    return render(request, "finance/categories.html", {"categories": records})


@login_required
@transaction.atomic
def category_edit(request, pk=None):
    membership = get_active_membership(request.user)
    record = None
    if pk:
        record = get_object_or_404(
            Category,
            pk=pk,
            household=membership.household,
        )
    form = CategoryForm(request.POST or None, instance=record)
    if request.method == "POST" and form.is_valid():
        category = form.save(commit=False)
        category.household = membership.household
        category.save()
        return redirect("categories")
    return render(request, "finance/category_form.html", {"form": form})
