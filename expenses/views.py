from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render

from core.access import get_household_object, household_member_required
from core.models import HouseholdMembership
from finance_accounts.models import Category
from finance_accounts.services import ensure_default_categories

from .forms import ExpenseEntryForm
from .models import ExpenseEntry
from .services import filter_expense_entries, save_expense_entry, void_expense_entry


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
def expense_edit(request, pk=None):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    entry = get_household_object(request.user, ExpenseEntry, pk=pk) if pk else None
    if entry and entry.is_void:
        messages.error(request, "Voided expense entries cannot be edited.")
        return redirect("expense_detail", pk=entry.pk)

    form = ExpenseEntryForm(
        request.POST or None,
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
