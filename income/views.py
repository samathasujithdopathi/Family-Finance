from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render

from core.access import get_household_object, household_member_required
from core.models import HouseholdMembership
from finance_accounts.models import Category
from finance_accounts.services import ensure_default_categories

from .forms import IncomeEntryForm
from .models import IncomeEntry
from .services import filter_income_entries, save_income_entry, void_income_entry


@household_member_required
def income_list(request):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    filtered = filter_income_entries(membership.household, request.GET)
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
        "income/list.html",
        {
            "page_obj": page_obj,
            "entries": page_obj.object_list,
            "total_active_amount": filtered.total_active_amount,
            "active_count": filtered.active_count,
            "void_count": filtered.void_count,
            "by_category": filtered.by_category,
            "by_member": filtered.by_member,
            "categories": membership.household.categories.filter(
                category_type=Category.CategoryType.INCOME
            ).order_by("-is_active", "name"),
            "accounts": membership.household.financial_accounts.order_by(
                "-is_active", "name"
            ),
            "members": members,
            "show_void": request.GET.get("show_void") == "1",
            "filter_querystring": query_params.urlencode(),
        },
    )


@household_member_required
def income_detail(request, pk):
    entry = get_household_object(request.user, IncomeEntry, pk=pk)
    return render(request, "income/detail.html", {"entry": entry})


@household_member_required
def income_edit(request, pk=None):
    membership = request.household_membership
    ensure_default_categories(membership.household, actor=request.user)
    entry = get_household_object(request.user, IncomeEntry, pk=pk) if pk else None
    if entry and entry.is_void:
        messages.error(request, "Voided income entries cannot be edited.")
        return redirect("income_detail", pk=entry.pk)

    form = IncomeEntryForm(
        request.POST or None,
        instance=entry,
        membership=membership,
    )
    if request.method == "POST" and form.is_valid():
        record = save_income_entry(
            household=membership.household,
            actor=request.user,
            form=form,
            instance=entry,
        )
        messages.success(
            request,
            "Income entry updated." if entry else "Income entry recorded.",
        )
        return redirect("income_detail", pk=record.pk)
    return render(
        request,
        "income/form.html",
        {"form": form, "entry": entry},
    )


@household_member_required
def income_void(request, pk):
    membership = request.household_membership
    entry = get_household_object(request.user, IncomeEntry, pk=pk)
    if entry.is_void:
        messages.info(request, "This income entry is already voided.")
        return redirect("income_detail", pk=entry.pk)

    if request.method == "POST":
        reason = request.POST.get("reason", "")
        try:
            void_income_entry(
                household=membership.household,
                actor=request.user,
                entry=entry,
                reason=reason,
            )
        except ValidationError as exc:
            return render(
                request,
                "income/void.html",
                {"entry": entry, "error": " ".join(exc.messages)},
            )
        messages.success(request, "Income entry voided with audit history.")
        return redirect("income_detail", pk=entry.pk)
    return render(request, "income/void.html", {"entry": entry})
