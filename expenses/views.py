from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from core.access import get_active_membership

from .forms import ExpenseEntryForm
from .models import ExpenseEntry


def apply_filters(entries, request):
    month = request.GET.get("month")
    if month:
        try:
            year, month_number = (int(value) for value in month.split("-", 1))
            entries = entries.filter(
                transaction_date__year=year,
                transaction_date__month=month_number,
            )
        except (TypeError, ValueError):
            pass
    if request.GET.get("start"):
        entries = entries.filter(transaction_date__gte=request.GET["start"])
    if request.GET.get("end"):
        entries = entries.filter(transaction_date__lte=request.GET["end"])
    if request.GET.get("category"):
        entries = entries.filter(category_id=request.GET["category"])
    if request.GET.get("account"):
        entries = entries.filter(account_id=request.GET["account"])
    if request.GET.get("creator"):
        entries = entries.filter(created_by_id=request.GET["creator"])
    return entries


@login_required
def expense_list(request):
    membership = get_active_membership(request.user)
    entries = apply_filters(
        ExpenseEntry.objects.filter(household=membership.household),
        request,
    )
    return render(
        request,
        "expenses/list.html",
        {
            "entries": entries,
            "categories": membership.household.categories.filter(
                category_type="EXPENSE"
            ),
            "accounts": membership.household.financial_accounts.all(),
        },
    )


@login_required
def expense_detail(request, pk):
    membership = get_active_membership(request.user)
    entry = get_object_or_404(
        ExpenseEntry,
        pk=pk,
        household=membership.household,
    )
    return render(request, "expenses/detail.html", {"entry": entry})


@login_required
@transaction.atomic
def expense_edit(request, pk=None):
    membership = get_active_membership(request.user)
    entry = None
    if pk:
        entry = get_object_or_404(
            ExpenseEntry,
            pk=pk,
            household=membership.household,
        )
    form = ExpenseEntryForm(
        request.POST or None,
        instance=entry,
        membership=membership,
    )
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        record.household = membership.household
        record.created_by = entry.created_by if entry else request.user
        record.updated_by = request.user
        record.save()
        return redirect("expense_detail", pk=record.pk)
    return render(request, "expenses/form.html", {"form": form})


@login_required
@transaction.atomic
def expense_void(request, pk):
    membership = get_active_membership(request.user)
    entry = get_object_or_404(
        ExpenseEntry,
        pk=pk,
        household=membership.household,
    )
    if request.method == "POST":
        reason = request.POST.get("reason", "").strip()
        if not reason:
            return render(
                request,
                "expenses/void.html",
                {"entry": entry, "error": "A void reason is required."},
            )
        entry.is_void = True
        entry.void_reason = reason
        entry.updated_by = request.user
        entry.save(update_fields=["is_void", "void_reason", "updated_by", "updated_at"])
        return redirect("expense_detail", pk=entry.pk)
    return render(request, "expenses/void.html", {"entry": entry})
