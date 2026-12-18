from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from core.dates import month_bounds, parse_date_param, parse_month_param
from core.models import AuditEvent, HouseholdMembership
from finance_accounts.services import ZERO_INR, quantize_inr

from .models import IncomeEntry


@dataclass(frozen=True)
class IncomeFilterResult:
    queryset: object
    total_active_amount: Decimal
    active_count: int
    void_count: int
    by_category: list
    by_member: list
    invalid_filters: tuple[str, ...]


@transaction.atomic
def save_income_entry(
    *, household, actor, form, instance: IncomeEntry | None = None
) -> IncomeEntry:
    """Create or update an IncomeEntry inside a transaction with AuditEvent."""
    is_new = instance is None
    if not is_new and instance.is_void:
        raise ValidationError("Voided income entries cannot be edited.")

    entry = form.save(commit=False)
    entry.household = household
    if is_new:
        entry.created_by = actor
    else:
        entry.created_by = instance.created_by
    entry.updated_by = actor
    entry.full_clean()
    entry.save()

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="income_entry.create" if is_new else "income_entry.update",
        model_label="income.IncomeEntry",
        object_id=str(entry.pk),
        metadata={
            "category_id": entry.category_id,
            "account_id": entry.account_id,
            "transaction_date": entry.transaction_date.isoformat(),
            "changed_fields": list(form.changed_data) if not is_new else [],
        },
    )
    return entry


@transaction.atomic
def void_income_entry(
    *, household, actor, entry: IncomeEntry, reason: str
) -> IncomeEntry:
    """Soft-void an IncomeEntry with a mandatory reason and AuditEvent."""
    if entry.household_id != household.id:
        raise ValidationError("Income entry does not belong to this household.")
    if entry.is_void:
        raise ValidationError("This income entry is already voided.")
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("A void reason is required.")

    entry.is_void = True
    entry.void_reason = cleaned_reason
    entry.updated_by = actor
    entry.save(update_fields=["is_void", "void_reason", "updated_by", "updated_at"])

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="income_entry.void",
        model_label="income.IncomeEntry",
        object_id=str(entry.pk),
        metadata={
            "transaction_date": entry.transaction_date.isoformat(),
            "void_reason_recorded": True,
        },
    )
    return entry


def filter_income_entries(household, params) -> IncomeFilterResult:
    """Filter household income entries safely without failing on bad query params."""
    qs = (
        IncomeEntry.objects.filter(household=household)
        .select_related("category", "account", "created_by", "updated_by")
        .order_by("-transaction_date", "-pk")
    )
    invalid_filters: list[str] = []

    raw_month = (params.get("month") or "").strip()
    if raw_month:
        parsed_month = parse_month_param(raw_month)
        if parsed_month:
            start_day, end_day = month_bounds(*parsed_month)
            qs = qs.filter(transaction_date__range=(start_day, end_day))
        else:
            invalid_filters.append("month")

    raw_start = (params.get("start") or "").strip()
    if raw_start:
        parsed_start = parse_date_param(raw_start)
        if parsed_start:
            qs = qs.filter(transaction_date__gte=parsed_start)
        else:
            invalid_filters.append("start")

    raw_end = (params.get("end") or "").strip()
    if raw_end:
        parsed_end = parse_date_param(raw_end)
        if parsed_end:
            qs = qs.filter(transaction_date__lte=parsed_end)
        else:
            invalid_filters.append("end")

    raw_category = (params.get("category") or "").strip()
    if raw_category:
        if (
            raw_category.isdigit()
            and household.categories.filter(
                pk=int(raw_category), category_type="INCOME"
            ).exists()
        ):
            qs = qs.filter(category_id=int(raw_category))
        else:
            invalid_filters.append("category")

    raw_account = (params.get("account") or "").strip()
    if raw_account:
        if (
            raw_account.isdigit()
            and household.financial_accounts.filter(pk=int(raw_account)).exists()
        ):
            qs = qs.filter(account_id=int(raw_account))
        else:
            invalid_filters.append("account")

    raw_creator = (params.get("creator") or "").strip()
    if raw_creator:
        member_ids = set(
            HouseholdMembership.objects.filter(household=household).values_list(
                "user_id", flat=True
            )
        )
        if raw_creator.isdigit() and int(raw_creator) in member_ids:
            qs = qs.filter(created_by_id=int(raw_creator))
        else:
            invalid_filters.append("creator")

    show_void = params.get("show_void") == "1"
    active_qs = qs.filter(is_void=False)
    void_count = qs.filter(is_void=True).count()
    display_qs = qs if show_void else active_qs

    total_active = active_qs.aggregate(total=Sum("amount"))["total"]
    by_category = [
        {
            "category_id": row["category_id"],
            "category_name": row["category__name"],
            "total": quantize_inr(row["total"]),
        }
        for row in active_qs.values("category_id", "category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total", "category__name")
        if row["total"] is not None
    ]
    by_member = [
        {
            "username": row["created_by__username"],
            "total": quantize_inr(row["total"]),
        }
        for row in active_qs.values("created_by__username")
        .annotate(total=Sum("amount"))
        .order_by("-total", "created_by__username")
        if row["total"] is not None
    ]

    return IncomeFilterResult(
        queryset=display_qs,
        total_active_amount=(
            quantize_inr(total_active) if total_active is not None else ZERO_INR
        ),
        active_count=active_qs.count(),
        void_count=void_count,
        by_category=by_category,
        by_member=by_member,
        invalid_filters=tuple(invalid_filters),
    )
