from django.contrib import messages
from django.shortcuts import redirect, render

from core.access import get_household_object, household_member_required

from .forms import BalanceAdjustmentForm, CategoryForm, FinancialAccountForm
from .models import BalanceAdjustment, Category, FinancialAccount
from .services import (
    calculate_account_balance,
    calculate_household_cash_summary,
    deactivate_category,
    deactivate_financial_account,
    ensure_default_categories,
    record_balance_adjustment,
    save_category,
    save_financial_account,
)


@household_member_required
def accounts(request):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    cash_summary = calculate_household_cash_summary(membership.household)
    active_summaries = [
        summary
        for summary in cash_summary.account_summaries
        if summary.account.is_active
    ]
    inactive_summaries = [
        summary
        for summary in cash_summary.account_summaries
        if not summary.account.is_active
    ]
    return render(
        request,
        "finance/accounts.html",
        {
            "active_summaries": active_summaries,
            "inactive_summaries": inactive_summaries,
            "active_tracked_cash": cash_summary.active_tracked_cash,
        },
    )


@household_member_required
def account_edit(request, pk=None):
    membership = request.household_membership
    record = get_household_object(request.user, FinancialAccount, pk=pk) if pk else None
    form = FinancialAccountForm(
        request.POST or None,
        instance=record,
        household=membership.household,
    )
    if request.method == "POST" and form.is_valid():
        account = save_financial_account(
            household=membership.household,
            actor=request.user,
            form=form,
            instance=record,
        )
        action_word = "updated" if record else "created"
        messages.success(request, f"Account '{account.name}' {action_word}.")
        return redirect("finance_accounts")
    return render(
        request,
        "finance/account_form.html",
        {"form": form, "account": record},
    )


@household_member_required
def account_deactivate(request, pk):
    membership = request.household_membership
    record = get_household_object(request.user, FinancialAccount, pk=pk)
    if request.method == "POST":
        if not record.is_active:
            messages.info(request, f"Account '{record.name}' is already inactive.")
        else:
            deactivate_financial_account(
                household=membership.household,
                actor=request.user,
                account=record,
            )
            messages.success(
                request,
                f"Account '{record.name}' deactivated. Historical records preserved.",
            )
        return redirect("finance_accounts")
    summary = calculate_account_balance(record)
    return render(
        request,
        "finance/account_deactivate.html",
        {"account": record, "summary": summary},
    )


@household_member_required
def categories(request):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    records = Category.objects.filter(household=membership.household).order_by(
        "-is_active", "name"
    )
    income_categories = [
        item for item in records if item.category_type == Category.CategoryType.INCOME
    ]
    expense_categories = [
        item for item in records if item.category_type == Category.CategoryType.EXPENSE
    ]
    return render(
        request,
        "finance/categories.html",
        {
            "income_categories": income_categories,
            "expense_categories": expense_categories,
        },
    )


@household_member_required
def category_edit(request, pk=None):
    membership = request.household_membership
    record = get_household_object(request.user, Category, pk=pk) if pk else None
    form = CategoryForm(
        request.POST or None,
        instance=record,
        household=membership.household,
    )
    if request.method == "POST" and form.is_valid():
        category = save_category(
            household=membership.household,
            actor=request.user,
            form=form,
            instance=record,
        )
        action_word = "updated" if record else "created"
        messages.success(request, f"Category '{category.name}' {action_word}.")
        return redirect("categories")
    return render(
        request,
        "finance/category_form.html",
        {
            "form": form,
            "category": record,
            "has_transactions": record.has_transactions() if record else False,
        },
    )


@household_member_required
def category_deactivate(request, pk):
    membership = request.household_membership
    record = get_household_object(request.user, Category, pk=pk)
    if request.method == "POST":
        if not record.is_active:
            messages.info(request, f"Category '{record.name}' is already inactive.")
        else:
            deactivate_category(
                household=membership.household,
                actor=request.user,
                category=record,
            )
            messages.success(
                request,
                f"Category '{record.name}' deactivated. Historical records preserved.",
            )
        return redirect("categories")
    return render(
        request,
        "finance/category_deactivate.html",
        {"category": record},
    )


@household_member_required
def balance_adjustments(request, pk=None):
    membership = request.household_membership
    selected_account = (
        get_household_object(request.user, FinancialAccount, pk=pk) if pk else None
    )
    filter_account_id = request.GET.get("account", "").strip()
    if selected_account is None and filter_account_id.isdigit():
        selected_account = FinancialAccount.objects.filter(
            household=membership.household,
            pk=int(filter_account_id),
        ).first()

    initial = (
        {"account": selected_account}
        if selected_account and selected_account.is_active
        else None
    )
    form = BalanceAdjustmentForm(
        request.POST or None,
        household=membership.household,
        initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        adjustment = record_balance_adjustment(
            household=membership.household,
            actor=request.user,
            account=form.cleaned_data["account"],
            adjustment_date=form.cleaned_data["adjustment_date"],
            amount=form.cleaned_data["amount"],
            reason=form.cleaned_data["reason"],
        )
        messages.success(
            request,
            f"Recorded balance adjustment for '{adjustment.account.name}'.",
        )
        if pk:
            return redirect("account_adjustments", pk=pk)
        return redirect("balance_adjustments")

    adjustments_qs = BalanceAdjustment.objects.filter(
        household=membership.household
    ).select_related("account", "created_by")
    if selected_account is not None:
        adjustments_qs = adjustments_qs.filter(account=selected_account)

    account_summary = (
        calculate_account_balance(selected_account)
        if selected_account is not None
        else None
    )
    household_accounts = FinancialAccount.objects.filter(
        household=membership.household
    ).order_by("-is_active", "name")
    has_active_accounts = household_accounts.filter(is_active=True).exists()

    return render(
        request,
        "finance/adjustments.html",
        {
            "form": form,
            "adjustments": adjustments_qs,
            "selected_account": selected_account,
            "account_summary": account_summary,
            "household_accounts": household_accounts,
            "has_active_accounts": has_active_accounts,
            "scoped_to_account_route": pk is not None,
        },
    )
