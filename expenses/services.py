from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from core.dates import month_bounds, parse_date_param, parse_month_param
from core.models import AuditEvent, HouseholdMembership
from core.uploads import delete_unreferenced_receipt, store_private_receipt
from finance_accounts.services import ZERO_INR, quantize_inr

from .models import BudgetCategoryLimit, ExpenseEntry, MonthlyBudget


@dataclass(frozen=True)
class ExpenseFilterResult:
    queryset: object
    total_active_amount: Decimal
    cash_bank_total: Decimal
    credit_card_total: Decimal
    active_count: int
    void_count: int
    by_category: list
    by_member: list
    invalid_filters: tuple[str, ...]


@transaction.atomic
def save_expense_entry(
    *, household, actor, form, instance: ExpenseEntry | None = None
) -> ExpenseEntry:
    """Create or update an ExpenseEntry inside a transaction with AuditEvent."""
    is_new = instance is None
    if not is_new and instance.is_void:
        raise ValidationError("Voided expense entries cannot be edited.")

    entry = form.save(commit=False)
    entry.household = household
    old_receipt_path = instance.receipt_file_path if not is_new else ""
    if is_new:
        entry.created_by = actor
    else:
        entry.created_by = instance.created_by
    entry.updated_by = actor
    uploaded = form.cleaned_data.get("receipt_upload")
    if uploaded is not None:
        entry.receipt_file_path = store_private_receipt(
            household_id=household.id, uploaded_file=uploaded
        )
    entry.full_clean()
    entry.save()

    if old_receipt_path and old_receipt_path != entry.receipt_file_path:
        hh_id = household.id
        obsolete_path = old_receipt_path
        transaction.on_commit(
            lambda: delete_unreferenced_receipt(
                household_id=hh_id, relative_path=obsolete_path
            )
        )

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="expense_entry.create" if is_new else "expense_entry.update",
        model_label="expenses.ExpenseEntry",
        object_id=str(entry.pk),
        metadata={
            "category_id": entry.category_id,
            "account_id": entry.account_id,
            "payment_method": entry.payment_method,
            "transaction_date": entry.transaction_date.isoformat(),
            "changed_fields": list(form.changed_data) if not is_new else [],
        },
    )
    return entry


@transaction.atomic
def void_expense_entry(
    *, household, actor, entry: ExpenseEntry, reason: str
) -> ExpenseEntry:
    """Soft-void an ExpenseEntry with a mandatory reason and AuditEvent."""
    if entry.household_id != household.id:
        raise ValidationError("Expense entry does not belong to this household.")
    if entry.is_void:
        raise ValidationError("This expense entry is already voided.")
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
        action="expense_entry.void",
        model_label="expenses.ExpenseEntry",
        object_id=str(entry.pk),
        metadata={
            "transaction_date": entry.transaction_date.isoformat(),
            "payment_method": entry.payment_method,
            "void_reason_recorded": True,
        },
    )
    return entry


def filter_expense_entries(household, params) -> ExpenseFilterResult:
    """Filter household expense entries safely without raising on bad query params."""
    qs = (
        ExpenseEntry.objects.filter(household=household)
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
                pk=int(raw_category), category_type="EXPENSE"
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

    raw_payment_method = (params.get("payment_method") or "").strip()
    if raw_payment_method:
        valid_methods = {choice[0] for choice in ExpenseEntry.PaymentMethod.choices}
        if raw_payment_method in valid_methods:
            qs = qs.filter(payment_method=raw_payment_method)
        else:
            invalid_filters.append("payment_method")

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
    card_total = active_qs.filter(
        payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD
    ).aggregate(total=Sum("amount"))["total"]
    cash_bank_total = active_qs.exclude(
        payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD
    ).aggregate(total=Sum("amount"))["total"]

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

    return ExpenseFilterResult(
        queryset=display_qs,
        total_active_amount=(
            quantize_inr(total_active) if total_active is not None else ZERO_INR
        ),
        cash_bank_total=(
            quantize_inr(cash_bank_total) if cash_bank_total is not None else ZERO_INR
        ),
        credit_card_total=(
            quantize_inr(card_total) if card_total is not None else ZERO_INR
        ),
        active_count=active_qs.count(),
        void_count=void_count,
        by_category=by_category,
        by_member=by_member,
        invalid_filters=tuple(invalid_filters),
    )


def previous_year_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _compute_utilisation_and_alert(
    actual: Decimal, effective_limit: Decimal, threshold_percent: int
) -> tuple[Decimal, str]:
    """Compute utilisation % and alert level (OK, APPROACHING, EXCEEDED)."""
    if effective_limit <= ZERO_INR:
        if actual > ZERO_INR:
            return Decimal("100.00"), "EXCEEDED"
        return ZERO_INR, "OK"

    utilisation = quantize_inr((actual / effective_limit) * Decimal("100"))
    if actual > effective_limit:
        return utilisation, "EXCEEDED"
    if utilisation >= Decimal(threshold_percent):
        return utilisation, "APPROACHING"
    return utilisation, "OK"


@dataclass(frozen=True)
class CategoryBudgetStatus:
    category_id: int
    category_name: str
    planned_limit: Decimal
    carry_forward_amount: Decimal
    effective_limit: Decimal
    actual_spent: Decimal
    remaining: Decimal
    utilisation_percent: Decimal
    alert_status: str
    has_explicit_limit: bool


@dataclass(frozen=True)
class MonthlyBudgetReport:
    budget: MonthlyBudget | None
    selected_month: str
    year: int
    month: int
    planned_total: Decimal
    carry_forward_amount: Decimal
    effective_total: Decimal
    actual_total: Decimal
    remaining_total: Decimal
    utilisation_percent: Decimal
    alert_status: str
    category_rows: tuple[CategoryBudgetStatus, ...]
    unbudgeted_total: Decimal


def _expense_totals_for_month(
    household, year: int, month: int
) -> tuple[Decimal, dict[int, tuple[str, Decimal]]]:
    """Return total non-void expenses (incl. credit card) and by-category map."""
    start_day, end_day = month_bounds(year, month)
    qs = ExpenseEntry.objects.filter(
        household=household,
        is_void=False,
        transaction_date__range=(start_day, end_day),
    )
    raw_total = qs.aggregate(total=Sum("amount"))["total"]
    actual_total = quantize_inr(raw_total) if raw_total is not None else ZERO_INR
    by_cat: dict[int, tuple[str, Decimal]] = {}
    for row in (
        qs.values("category_id", "category__name")
        .annotate(total=Sum("amount"))
        .order_by("category__name")
    ):
        if row["total"] is not None:
            by_cat[row["category_id"]] = (
                row["category__name"],
                quantize_inr(row["total"]),
            )
    return actual_total, by_cat


def get_monthly_budget_report(household, year: int, month: int) -> MonthlyBudgetReport:
    """
    Build monthly and per-category budget-vs-actual report.

    Actual spending derives from ExpenseEntry.transaction_date (including credit-card
    purchases, excluding voided entries) and never double-counts card payments.
    Carry-forward is applied only when explicitly enabled on the target budget.
    """
    budget = (
        MonthlyBudget.objects.filter(household=household, year=year, month=month)
        .prefetch_related("category_limits__category")
        .first()
    )
    actual_total, actual_by_cat = _expense_totals_for_month(household, year, month)

    if budget is None:
        unbudgeted_rows = tuple(
            CategoryBudgetStatus(
                category_id=cat_id,
                category_name=cat_name,
                planned_limit=ZERO_INR,
                carry_forward_amount=ZERO_INR,
                effective_limit=ZERO_INR,
                actual_spent=spent,
                remaining=quantize_inr(-spent),
                utilisation_percent=Decimal("100.00") if spent > ZERO_INR else ZERO_INR,
                alert_status="UNBUDGETED",
                has_explicit_limit=False,
            )
            for cat_id, (cat_name, spent) in sorted(
                actual_by_cat.items(), key=lambda item: item[1][1], reverse=True
            )
        )
        return MonthlyBudgetReport(
            budget=None,
            selected_month=f"{year:04d}-{month:02d}",
            year=year,
            month=month,
            planned_total=ZERO_INR,
            carry_forward_amount=ZERO_INR,
            effective_total=ZERO_INR,
            actual_total=actual_total,
            remaining_total=quantize_inr(-actual_total),
            utilisation_percent=ZERO_INR,
            alert_status="UNCONFIGURED",
            category_rows=unbudgeted_rows,
            unbudgeted_total=actual_total,
        )

    prior_year, prior_month = previous_year_month(year, month)
    prior_budget = MonthlyBudget.objects.filter(
        household=household, year=prior_year, month=prior_month
    ).first()
    prior_actual_total, prior_by_cat = _expense_totals_for_month(
        household, prior_year, prior_month
    )

    carry_forward_amount = ZERO_INR
    if budget.carry_forward_enabled and prior_budget is not None:
        carry_forward_amount = quantize_inr(
            max(prior_budget.total_limit - prior_actual_total, ZERO_INR)
        )

    planned_total = quantize_inr(budget.total_limit)
    effective_total = quantize_inr(planned_total + carry_forward_amount)
    remaining_total = quantize_inr(effective_total - actual_total)
    utilisation_pct, alert_status = _compute_utilisation_and_alert(
        actual_total, effective_total, budget.alert_threshold_percent
    )

    prior_cat_limits = (
        {
            lim.category_id: lim.limit_amount
            for lim in prior_budget.category_limits.all()
        }
        if prior_budget is not None
        else {}
    )

    rows: list[CategoryBudgetStatus] = []
    budgeted_cat_ids: set[int] = set()
    for limit_obj in budget.category_limits.all():
        cat_id = limit_obj.category_id
        budgeted_cat_ids.add(cat_id)
        planned_cat = quantize_inr(limit_obj.limit_amount)
        cat_cf = ZERO_INR
        if limit_obj.carry_forward_enabled and cat_id in prior_cat_limits:
            prior_spent = prior_by_cat.get(cat_id, ("", ZERO_INR))[1]
            cat_cf = quantize_inr(max(prior_cat_limits[cat_id] - prior_spent, ZERO_INR))
        effective_cat = quantize_inr(planned_cat + cat_cf)
        actual_cat = actual_by_cat.get(cat_id, (limit_obj.category.name, ZERO_INR))[1]
        remaining_cat = quantize_inr(effective_cat - actual_cat)
        cat_pct, cat_alert = _compute_utilisation_and_alert(
            actual_cat, effective_cat, budget.alert_threshold_percent
        )
        rows.append(
            CategoryBudgetStatus(
                category_id=cat_id,
                category_name=limit_obj.category.name,
                planned_limit=planned_cat,
                carry_forward_amount=cat_cf,
                effective_limit=effective_cat,
                actual_spent=actual_cat,
                remaining=remaining_cat,
                utilisation_percent=cat_pct,
                alert_status=cat_alert,
                has_explicit_limit=True,
            )
        )

    unbudgeted_total = ZERO_INR
    for cat_id, (cat_name, spent) in sorted(
        actual_by_cat.items(), key=lambda item: item[1][1], reverse=True
    ):
        if cat_id in budgeted_cat_ids:
            continue
        unbudgeted_total = quantize_inr(unbudgeted_total + spent)
        rows.append(
            CategoryBudgetStatus(
                category_id=cat_id,
                category_name=cat_name,
                planned_limit=ZERO_INR,
                carry_forward_amount=ZERO_INR,
                effective_limit=ZERO_INR,
                actual_spent=spent,
                remaining=quantize_inr(-spent),
                utilisation_percent=Decimal("100.00") if spent > ZERO_INR else ZERO_INR,
                alert_status="UNBUDGETED",
                has_explicit_limit=False,
            )
        )

    return MonthlyBudgetReport(
        budget=budget,
        selected_month=budget.month_label,
        year=year,
        month=month,
        planned_total=planned_total,
        carry_forward_amount=carry_forward_amount,
        effective_total=effective_total,
        actual_total=actual_total,
        remaining_total=remaining_total,
        utilisation_percent=utilisation_pct,
        alert_status=alert_status,
        category_rows=tuple(rows),
        unbudgeted_total=unbudgeted_total,
    )


@transaction.atomic
def save_monthly_budget(
    *,
    household,
    actor,
    year: int,
    month: int,
    total_limit: Decimal,
    alert_threshold_percent: int,
    carry_forward_enabled: bool,
    notes: str,
    category_limits: dict[int, tuple[Decimal, bool]],
) -> MonthlyBudget:
    """Create or update a MonthlyBudget and its category limits with AuditEvent."""
    existing = MonthlyBudget.objects.filter(
        household=household, year=year, month=month
    ).first()
    is_new = existing is None
    budget = existing or MonthlyBudget(
        household=household, year=year, month=month, created_by=actor
    )
    budget.total_limit = quantize_inr(total_limit)
    budget.alert_threshold_percent = alert_threshold_percent
    budget.carry_forward_enabled = carry_forward_enabled
    budget.notes = (notes or "").strip()
    budget.updated_by = actor
    budget.full_clean()
    budget.save()

    valid_categories = {
        cat.pk: cat
        for cat in household.categories.filter(
            pk__in=category_limits.keys(), category_type="EXPENSE"
        )
    }
    for cat_id, (limit_amount, cat_cf) in category_limits.items():
        category = valid_categories.get(cat_id)
        if category is None:
            raise ValidationError("Invalid expense category for budget limit.")
        existing_limit = BudgetCategoryLimit.objects.filter(
            budget=budget, category=category
        ).first()
        if limit_amount <= ZERO_INR and not cat_cf:
            if existing_limit is not None:
                existing_limit.delete()
            continue
        limit_obj = existing_limit or BudgetCategoryLimit(
            household=household, budget=budget, category=category
        )
        limit_obj.limit_amount = quantize_inr(limit_amount)
        limit_obj.carry_forward_enabled = cat_cf
        limit_obj.full_clean()
        limit_obj.save()

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="monthly_budget.create" if is_new else "monthly_budget.update",
        model_label="expenses.MonthlyBudget",
        object_id=str(budget.pk),
        metadata={
            "year": year,
            "month": month,
            "carry_forward_enabled": carry_forward_enabled,
            "category_limit_count": budget.category_limits.count(),
        },
    )
    return budget


@transaction.atomic
def copy_prior_month_budget(
    *, household, actor, target_year: int, target_month: int
) -> MonthlyBudget:
    """Copy prior month's budget into target month without modifying prior month."""
    if MonthlyBudget.objects.filter(
        household=household, year=target_year, month=target_month
    ).exists():
        raise ValidationError("A budget already exists for the selected month.")

    prior_year, prior_month = previous_year_month(target_year, target_month)
    prior_budget = (
        MonthlyBudget.objects.filter(
            household=household, year=prior_year, month=prior_month
        )
        .prefetch_related("category_limits")
        .first()
    )
    if prior_budget is None:
        raise ValidationError("No budget exists for the prior month to copy.")

    copied = MonthlyBudget.objects.create(
        household=household,
        year=target_year,
        month=target_month,
        total_limit=prior_budget.total_limit,
        alert_threshold_percent=prior_budget.alert_threshold_percent,
        carry_forward_enabled=prior_budget.carry_forward_enabled,
        notes=prior_budget.notes,
        created_by=actor,
        updated_by=actor,
    )
    for lim in prior_budget.category_limits.all():
        BudgetCategoryLimit.objects.create(
            household=household,
            budget=copied,
            category=lim.category,
            limit_amount=lim.limit_amount,
            carry_forward_enabled=lim.carry_forward_enabled,
        )

    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="monthly_budget.copy",
        model_label="expenses.MonthlyBudget",
        object_id=str(copied.pk),
        metadata={
            "source_month": prior_budget.month_label,
            "target_month": copied.month_label,
        },
    )
    return copied


def get_budget_history(household, *, limit: int = 12) -> list[MonthlyBudgetReport]:
    """Return historical budget-vs-actual reports across configured months."""
    budgets = list(
        MonthlyBudget.objects.filter(household=household).order_by("-year", "-month")[
            :limit
        ]
    )
    return [get_monthly_budget_report(household, b.year, b.month) for b in budgets]
