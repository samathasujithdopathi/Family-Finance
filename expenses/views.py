from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.urls import reverse

from core.access import get_household_object, household_member_required
from core.dates import resolve_selected_month
from core.models import HouseholdMembership
from core.uploads import resolve_private_upload_path
from finance_accounts.models import Category
from finance_accounts.services import ensure_default_categories

from .forms import ExpenseEntryForm, MonthlyBudgetForm
from .models import ExpenseEntry, MonthlyBudget
from .services import (
    copy_prior_month_budget,
    filter_expense_entries,
    get_budget_history,
    get_monthly_budget_report,
    save_expense_entry,
    save_monthly_budget,
    void_expense_entry,
)


@household_member_required
def expense_list(request):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    filtered = filter_expense_entries(membership.household, request.GET)
    if filtered.invalid_filters:
        messages.warning(
            request,
            "Ignored invalid filter parameter(s): "
            + ", ".join(filtered.invalid_filters),
        )
    paginator = Paginator(filtered.queryset, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    members = (
        HouseholdMembership.objects.filter(household=membership.household)
        .select_related("user")
        .order_by("user__username")
    )
    query_params = request.GET.copy()
    query_params.pop("page", None)

    return render(
        request,
        "expenses/list.html",
        {
            "page_obj": page_obj,
            "entries": page_obj.object_list,
            "total_active_amount": filtered.total_active_amount,
            "cash_bank_total": filtered.cash_bank_total,
            "credit_card_total": filtered.credit_card_total,
            "active_count": filtered.active_count,
            "void_count": filtered.void_count,
            "by_category": filtered.by_category,
            "by_member": filtered.by_member,
            "categories": membership.household.categories.filter(
                category_type=Category.CategoryType.EXPENSE
            ).order_by("-is_active", "name"),
            "accounts": membership.household.financial_accounts.order_by(
                "-is_active", "name"
            ),
            "payment_methods": ExpenseEntry.PaymentMethod.choices,
            "members": members,
            "show_void": request.GET.get("show_void") == "1",
            "filter_querystring": query_params.urlencode(),
        },
    )


@household_member_required
def expense_detail(request, pk):
    entry = get_household_object(request.user, ExpenseEntry, pk=pk)
    return render(request, "expenses/detail.html", {"entry": entry})


@household_member_required
def expense_receipt_download(request, pk):
    entry = get_household_object(request.user, ExpenseEntry, pk=pk)
    path = resolve_private_upload_path(entry.receipt_file_path)
    if path is None:
        raise Http404("Receipt not found.")
    response = FileResponse(path.open("rb"), as_attachment=True, filename=path.name)
    response["Cache-Control"] = "no-store, private"
    return response


@household_member_required
def expense_edit(request, pk=None):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    entry = get_household_object(request.user, ExpenseEntry, pk=pk) if pk else None
    if entry and entry.is_void:
        messages.error(request, "Voided expense entries cannot be edited.")
        return redirect("expense_detail", pk=entry.pk)

    form = ExpenseEntryForm(
        request.POST or None,
        request.FILES or None,
        instance=entry,
        membership=membership,
    )
    if request.method == "POST" and form.is_valid():
        record = save_expense_entry(
            household=membership.household,
            actor=request.user,
            form=form,
            instance=entry,
        )
        messages.success(
            request,
            "Expense entry updated." if entry else "Expense entry recorded.",
        )
        return redirect("expense_detail", pk=record.pk)
    return render(
        request,
        "expenses/form.html",
        {"form": form, "entry": entry},
    )


@household_member_required
def expense_void(request, pk):
    membership = request.household_membership
    entry = get_household_object(request.user, ExpenseEntry, pk=pk)
    if entry.is_void:
        messages.info(request, "This expense entry is already voided.")
        return redirect("expense_detail", pk=entry.pk)

    if request.method == "POST":
        reason = request.POST.get("reason", "")
        try:
            void_expense_entry(
                household=membership.household,
                actor=request.user,
                entry=entry,
                reason=reason,
            )
        except ValidationError as exc:
            return render(
                request,
                "expenses/void.html",
                {"entry": entry, "error": " ".join(exc.messages)},
            )
        messages.success(request, "Expense entry voided with audit history.")
        return redirect("expense_detail", pk=entry.pk)
    return render(request, "expenses/void.html", {"entry": entry})


@household_member_required
def budget_detail(request):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    year, month, was_invalid = resolve_selected_month(request.GET.get("month"))
    if was_invalid:
        messages.warning(
            request,
            "Invalid month format; showing the current month budget instead.",
        )
    report = get_monthly_budget_report(membership.household, year, month)
    return render(
        request,
        "expenses/budget_detail.html",
        {"report": report},
    )


@household_member_required
def budget_edit(request):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    year, month, was_invalid = resolve_selected_month(
        request.POST.get("target_month") or request.GET.get("month")
    )
    if was_invalid:
        messages.warning(
            request,
            "Invalid month format; editing the current month budget.",
        )
    budget = (
        MonthlyBudget.objects.filter(
            household=membership.household, year=year, month=month
        )
        .prefetch_related("category_limits")
        .first()
    )
    form = MonthlyBudgetForm(
        request.POST or None,
        household=membership.household,
        budget=budget,
    )
    if request.method == "POST" and form.is_valid():
        saved = save_monthly_budget(
            household=membership.household,
            actor=request.user,
            year=year,
            month=month,
            total_limit=form.cleaned_data["total_limit"],
            alert_threshold_percent=form.cleaned_data["alert_threshold_percent"],
            carry_forward_enabled=form.cleaned_data["carry_forward_enabled"],
            notes=form.cleaned_data["notes"],
            category_limits=form.get_category_limits_payload(),
        )
        messages.success(request, f"Budget for {saved.month_label} saved.")
        return redirect(f"{reverse('budget_detail')}?month={saved.month_label}")
    return render(
        request,
        "expenses/budget_form.html",
        {
            "form": form,
            "selected_month": f"{year:04d}-{month:02d}",
            "budget": budget,
        },
    )


@household_member_required
def budget_copy(request):
    membership = request.household_membership
    if request.method != "POST":
        return redirect("budget_detail")
    year, month, _ = resolve_selected_month(request.POST.get("target_month"))
    try:
        copied = copy_prior_month_budget(
            household=membership.household,
            actor=request.user,
            target_year=year,
            target_month=month,
        )
        messages.success(
            request, f"Copied prior month's budget to {copied.month_label}."
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(f"{reverse('budget_detail')}?month={year:04d}-{month:02d}")


@household_member_required
def budget_history(request):
    membership = request.household_membership
    history = get_budget_history(membership.household, limit=24)
    return render(
        request,
        "expenses/budget_history.html",
        {"history": history},
    )
